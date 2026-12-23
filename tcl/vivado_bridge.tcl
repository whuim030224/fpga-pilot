# =============================================================================
# FPGA-Pilot Vivado Persistent Tcl TCP Bridge (Tcl 8.5 / 8.6 compatible)
# =============================================================================
# Zero external packages required. Works in BOTH:
#   1) Vivado GUI Live Mode:
#        In Vivado Tcl Console:  source /path/to/fpga-pilot/tcl/vivado_bridge.tcl
#        (Non-blocking! Watch Vivado GUI update live as AI drives your design.)
#   2) Vivado Headless Persistent Mode:
#        vivado -mode tcl -nolog -nojournal -source vivado_bridge.tcl -tclargs --port 9999 --headless
#
# Wire Protocol (localhost-only, single-line hex-framed UTF-8):
#   Client -> Server:
#     PING <req_id>
#     INFO <req_id>
#     EXEC <req_id> <hex_encoded_utf8_tcl_script>
#     SHUTDOWN <req_id>
#   Server -> Client:
#     OK <req_id> <hex_encoded_utf8_payload>
#     ERR <req_id> <hex_encoded_utf8_error>
# =============================================================================

namespace eval ::fpga_pilot {
    variable server_sock ""
    variable listen_port 9999
    variable shutdown_flag 0
}

proc ::fpga_pilot::hex_encode {str} {
    set utf8_bytes [encoding convertto utf-8 $str]
    binary scan $utf8_bytes H* hex
    return $hex
}

proc ::fpga_pilot::hex_decode {hex} {
    if {$hex eq ""} {
        return ""
    }
    set raw_bytes [binary format H* $hex]
    return [encoding convertfrom utf-8 $raw_bytes]
}

proc ::fpga_pilot::send_reply {sock status req_id payload} {
    set encoded [::fpga_pilot::hex_encode $payload]
    catch {
        puts $sock "$status $req_id $encoded"
        flush $sock
    }
}

proc ::fpga_pilot::get_tool_info {} {
    set ver "unknown"
    if {![catch {set v [version -short]}]} {
        set ver $v
    } elseif {[info exists ::tcl_patchLevel]} {
        set ver "tcl-$::tcl_patchLevel"
    }
    set proj ""
    catch {
        set p [current_project -quiet]
        if {$p ne ""} {
            set proj $p
        }
    }
    return "version=$ver;project=$proj;port=$::fpga_pilot::listen_port"
}

proc ::fpga_pilot::handle_readable {sock addr port} {
    if {[eof $sock]} {
        catch {close $sock}
        return
    }
    if {[catch {gets $sock line} len]} {
        catch {close $sock}
        return
    }
    if {$len < 0} {
        if {[eof $sock]} {
            catch {close $sock}
        }
        return
    }

    set line [string trim $line]
    if {$line eq ""} {
        return
    }

    set parts [split $line " "]
    set op [lindex $parts 0]
    set req_id [lindex $parts 1]
    set arg [lindex $parts 2]

    if {$op eq "PING"} {
        ::fpga_pilot::send_reply $sock "OK" $req_id "PONG"
        return
    }

    if {$op eq "INFO"} {
        ::fpga_pilot::send_reply $sock "OK" $req_id [::fpga_pilot::get_tool_info]
        return
    }

    if {$op eq "SHUTDOWN"} {
        ::fpga_pilot::send_reply $sock "OK" $req_id "SHUTTING_DOWN"
        ::fpga_pilot::stop
        set ::fpga_pilot::shutdown_flag 1
        return
    }

    if {$op eq "EXEC"} {
        if {[catch {set script [::fpga_pilot::hex_decode $arg]} dec_err]} {
            ::fpga_pilot::send_reply $sock "ERR" $req_id "Decode error: $dec_err"
            return
        }
        set rc [catch {uplevel #0 $script} result]
        if {$rc == 0 || $rc == 2} {
            ::fpga_pilot::send_reply $sock "OK" $req_id $result
        } else {
            ::fpga_pilot::send_reply $sock "ERR" $req_id $result
        }
        return
    }

    ::fpga_pilot::send_reply $sock "ERR" $req_id "Unknown opcode: $op"
}

proc ::fpga_pilot::accept_client {sock addr port} {
    fconfigure $sock -blocking 0 -buffering line -translation auto -encoding utf-8
    fileevent $sock readable [list ::fpga_pilot::handle_readable $sock $addr $port]
}

proc ::fpga_pilot::stop {} {
    if {$::fpga_pilot::server_sock ne ""} {
        catch {close $::fpga_pilot::server_sock}
        set ::fpga_pilot::server_sock ""
        puts "\[FPGA-Pilot\] Vivado Tcl bridge stopped."
    }
}

proc ::fpga_pilot::start {{port 9999}} {
    ::fpga_pilot::stop
    set ::fpga_pilot::listen_port $port
    set ::fpga_pilot::shutdown_flag 0
    set ::fpga_pilot::server_sock [socket -server ::fpga_pilot::accept_client -myaddr 127.0.0.1 $port]
    puts "\[FPGA-Pilot\] Vivado Tcl bridge listening on 127.0.0.1:$port"
    puts "\[FPGA-Pilot\] Run `::fpga_pilot::stop` in Tcl Console to stop the bridge."
}

# --- Parse optional CLI args / environment variables ---
set _fp_port 9999
set _fp_headless 0

if {[info exists ::env(FPGA_PILOT_TCL_PORT)] && $::env(FPGA_PILOT_TCL_PORT) ne ""} {
    set _fp_port $::env(FPGA_PILOT_TCL_PORT)
}
if {[info exists ::env(FPGA_PILOT_HEADLESS)] && $::env(FPGA_PILOT_HEADLESS) eq "1"} {
    set _fp_headless 1
}

if {[info exists ::argv]} {
    set _idx 0
    while {$_idx < [llength $::argv]} {
        set _tok [lindex $::argv $_idx]
        if {$_tok eq "--port" && ($_idx + 1) < [llength $::argv]} {
            incr _idx
            set _fp_port [lindex $::argv $_idx]
        } elseif {$_tok eq "--headless"} {
            set _fp_headless 1
        }
        incr _idx
    }
}

::fpga_pilot::start $_fp_port

if {$_fp_headless} {
    puts "\[FPGA-Pilot\] Headless event loop active. Waiting for commands..."
    vwait ::fpga_pilot::shutdown_flag
    puts "\[FPGA-Pilot\] Headless bridge exiting cleanly."
}
