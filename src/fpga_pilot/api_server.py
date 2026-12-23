"""Platform-ready HTTP/JSON REST API sharing FpgaPilotService for future Web Dashboard integration."""

from __future__ import annotations

from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpga_pilot.core.sandbox import SandboxViolationError
from fpga_pilot.core.service import FpgaPilotService


def _error_response(exc: Exception, status_code: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": type(exc).__name__, "detail": str(exc)},
        status_code=status_code,
    )


def create_api_app(service: FpgaPilotService | None = None) -> Starlette:
    """Create a Starlette ASGI application exposing FPGA-Pilot REST endpoints."""
    svc = service or FpgaPilotService()

    async def health(_request: Request) -> JSONResponse:
        status = svc.get_environment_status()
        return JSONResponse({"ok": True, "backend": status.active_backend, "version": status.version})

    async def get_status(_request: Request) -> JSONResponse:
        return JSONResponse(svc.get_environment_status().model_dump())

    async def list_boards(_request: Request) -> JSONResponse:
        return JSONResponse({"boards": [b.model_dump() for b in svc.list_boards()]})

    async def get_board(request: Request) -> JSONResponse:
        board_id = request.path_params["board_id"]
        board = svc.get_board(board_id)
        if not board:
            return JSONResponse({"error": "NotFound", "detail": f"Unknown board '{board_id}'"}, status_code=404)
        return JSONResponse(board.model_dump())

    async def get_project(_request: Request) -> JSONResponse:
        proj = svc.get_active_project()
        return JSONResponse({"project": proj.model_dump() if proj else None})

    async def create_project(request: Request) -> JSONResponse:
        try:
            body: dict[str, Any] = await request.json()
            proj = svc.create_project(
                name=body["name"],
                board_id=body.get("board_id"),
                part=body.get("part"),
                directory=body.get("directory"),
                force=body.get("force", True),
            )
            return JSONResponse(proj.model_dump(), status_code=201)
        except (KeyError, ValueError) as exc:
            return _error_response(exc, 400)
        except SandboxViolationError as exc:
            return _error_response(exc, 403)

    async def open_project(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            proj = svc.open_project(body["xpr_path"])
            return JSONResponse(proj.model_dump())
        except FileNotFoundError as exc:
            return _error_response(exc, 404)
        except SandboxViolationError as exc:
            return _error_response(exc, 403)
        except Exception as exc:
            return _error_response(exc, 400)

    async def write_file(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            res = svc.write_hdl_file(
                relative_path=body["relative_path"],
                content=body["content"],
                fileset=body.get("fileset", "auto"),
                add_to_project=body.get("add_to_project", True),
                set_as_top=body.get("set_as_top", False),
                top_module=body.get("top_module"),
            )
            return JSONResponse(res)
        except SandboxViolationError as exc:
            return _error_response(exc, 403)
        except Exception as exc:
            return _error_response(exc, 400)

    async def lint_rtl(request: Request) -> JSONResponse:
        try:
            body = await request.json() if await request.body() else {}
            res = svc.lint_rtl(files=body.get("files"), top_module=body.get("top_module"))
            return JSONResponse(res.model_dump())
        except Exception as exc:
            return _error_response(exc, 400)

    async def validate_xdc(request: Request) -> JSONResponse:
        try:
            body = await request.json() if await request.body() else {}
            res = svc.validate_xdc(xdc_path=body.get("xdc_path"), board_id=body.get("board_id"))
            return JSONResponse(res.model_dump())
        except Exception as exc:
            return _error_response(exc, 400)

    async def run_sim(request: Request) -> JSONResponse:
        try:
            body = await request.json() if await request.body() else {}
            job = svc.run_simulation(
                top_module=body.get("top_module"),
                files=body.get("files"),
                runtime=body.get("runtime", "all"),
                wait=body.get("wait", True),
            )
            return JSONResponse(job.model_dump(), status_code=202 if not body.get("wait", True) else 200)
        except Exception as exc:
            return _error_response(exc, 400)

    async def run_synth(request: Request) -> JSONResponse:
        try:
            body = await request.json() if await request.body() else {}
            job = svc.run_synthesis(jobs=body.get("jobs"), wait=body.get("wait", False))
            return JSONResponse(job.model_dump(), status_code=202 if not body.get("wait", False) else 200)
        except Exception as exc:
            return _error_response(exc, 400)

    async def run_impl(request: Request) -> JSONResponse:
        try:
            body = await request.json() if await request.body() else {}
            job = svc.run_implementation(
                jobs=body.get("jobs"),
                generate_bitstream=body.get("generate_bitstream", True),
                wait=body.get("wait", False),
            )
            return JSONResponse(job.model_dump(), status_code=202 if not body.get("wait", False) else 200)
        except Exception as exc:
            return _error_response(exc, 400)

    async def list_jobs(request: Request) -> JSONResponse:
        limit = int(request.query_params.get("limit", "20"))
        return JSONResponse({"jobs": [j.model_dump() for j in svc.list_jobs(limit=limit)]})

    async def get_job(request: Request) -> JSONResponse:
        job_id = request.path_params["job_id"]
        try:
            return JSONResponse(svc.get_job_status(job_id).model_dump())
        except KeyError as exc:
            return _error_response(exc, 404)

    async def report_timing(request: Request) -> JSONResponse:
        stage = request.query_params.get("stage", "auto")
        max_paths = int(request.query_params.get("max_paths", "5"))
        return JSONResponse(svc.get_timing_report(stage=stage, max_paths=max_paths).model_dump())

    async def report_util(request: Request) -> JSONResponse:
        stage = request.query_params.get("stage", "auto")
        return JSONResponse(svc.get_utilization_report(stage=stage).model_dump())

    async def report_drc(request: Request) -> JSONResponse:
        max_warnings = int(request.query_params.get("max_warnings", "15"))
        return JSONResponse(svc.get_drc_and_log_summary(max_warnings=max_warnings).model_dump())

    async def run_tcl(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            res = svc.run_vivado_tcl(body["command"])
            return JSONResponse(res.model_dump())
        except Exception as exc:
            return _error_response(exc, 400)

    async def inspect_waveform(request: Request) -> JSONResponse:
        try:
            body = await request.json() if await request.body() else {}
            res = svc.inspect_waveform(
                vcd_path=body.get("vcd_path"),
                signals=body.get("signals"),
                start_time=body.get("start_time"),
                end_time=body.get("end_time"),
                max_transitions=body.get("max_transitions", 40),
                render_ascii=body.get("render_ascii", True),
                ascii_width=body.get("ascii_width", 64),
            )
            return JSONResponse(res.model_dump())
        except FileNotFoundError as exc:
            return _error_response(exc, 404)
        except Exception as exc:
            return _error_response(exc, 400)

    routes = [
        Route("/api/v1/health", health, methods=["GET"]),
        Route("/api/v1/status", get_status, methods=["GET"]),
        Route("/api/v1/boards", list_boards, methods=["GET"]),
        Route("/api/v1/boards/{board_id}", get_board, methods=["GET"]),
        Route("/api/v1/project", get_project, methods=["GET"]),
        Route("/api/v1/projects", create_project, methods=["POST"]),
        Route("/api/v1/projects/open", open_project, methods=["POST"]),
        Route("/api/v1/files", write_file, methods=["POST"]),
        Route("/api/v1/lint", lint_rtl, methods=["POST"]),
        Route("/api/v1/validate/xdc", validate_xdc, methods=["POST"]),
        Route("/api/v1/runs/simulation", run_sim, methods=["POST"]),
        Route("/api/v1/runs/synthesis", run_synth, methods=["POST"]),
        Route("/api/v1/runs/implementation", run_impl, methods=["POST"]),
        Route("/api/v1/jobs", list_jobs, methods=["GET"]),
        Route("/api/v1/jobs/{job_id}", get_job, methods=["GET"]),
        Route("/api/v1/reports/timing", report_timing, methods=["GET"]),
        Route("/api/v1/reports/utilization", report_util, methods=["GET"]),
        Route("/api/v1/reports/drc", report_drc, methods=["GET"]),
        Route("/api/v1/waveform/inspect", inspect_waveform, methods=["POST"]),
        Route("/api/v1/tcl", run_tcl, methods=["POST"]),
    ]

    middleware = [
        Middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
    ]
    return Starlette(routes=routes, middleware=middleware)
