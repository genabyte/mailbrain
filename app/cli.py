"""CLI local de MailBrain para sincronizar y analizar sin abrir la app.

Pensado para el Programador de tareas de Windows: ``python -m app.cli run``
sincroniza las cuentas reales y analiza los correos pendientes con el proveedor
local. El CLI **nunca** usa un proveedor cloud: el análisis cloud exige la
confirmación explícita de la interfaz web.

Salida segura: solo recuentos, identificadores de lote y códigos de error. No
incluye prompts, respuestas del modelo, cuerpos de correo ni secretos.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from app.db.models import MailAccount
from app.domain.enums import MailProviderKind, SyncStatus
from app.logging_conf import setup_logging
from app.services.batch_analysis import BatchAnalysisService, BatchJobView
from app.web import deps

DEFAULT_LIMIT = 25
MAX_LIMIT = 50
_REAL_TYPES = frozenset({MailProviderKind.IMAP.value, MailProviderKind.GRAPH.value})


class CliFailure(Exception):
    """Error controlado con código seguro para la salida del CLI."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _positive_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("limit debe ser un número entero") from None
    if not 1 <= limit <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"limit debe estar entre 1 y {MAX_LIMIT}")
    return limit


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Sincroniza y analiza correo con MailBrain, sin usar proveedores cloud.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    sync = commands.add_parser("sync", help="sincroniza las cuentas reales configuradas")
    sync.add_argument("--account", action="append", default=[], metavar="ID")
    sync.add_argument("--force", action="store_true", help="ignora el intervalo mínimo entre syncs")
    sync.add_argument("--json", action="store_true", help="salida JSON para automatización")

    analyze = commands.add_parser("analyze", help="analiza correos con el proveedor local")
    analyze.add_argument("--scope", choices=("pending", "selected"), default="pending")
    analyze.add_argument("--message", action="append", default=[], metavar="MSG-ID")
    analyze.add_argument("--account", default="", metavar="ID")
    analyze.add_argument("--limit", type=_positive_limit, default=DEFAULT_LIMIT)
    analyze.add_argument("--json", action="store_true", help="salida JSON para automatización")

    run = commands.add_parser("run", help="sync + análisis local (tarea programada)")
    run.add_argument("--account", action="append", default=[], metavar="ID")
    run.add_argument("--limit", type=_positive_limit, default=DEFAULT_LIMIT)
    run.add_argument("--force", action="store_true", help="ignora el intervalo mínimo entre syncs")
    run.add_argument("--json", action="store_true", help="salida JSON para automatización")
    return parser


def _prepare() -> None:
    deps.prepare_database()
    deps.recover_sync_runs()


def _real_accounts() -> list[MailAccount]:
    return [account for account in deps.get_account_repository().list() if account.type in _REAL_TYPES]


def _sync_accounts(requested: Sequence[str]) -> list[MailAccount]:
    accounts = deps.get_account_repository().list()
    if requested:
        by_id = {account.id: account for account in accounts}
        missing = [account_id for account_id in requested if account_id not in by_id]
        if missing:
            raise CliFailure("account_not_found")
        return [by_id[account_id] for account_id in dict.fromkeys(requested)]
    return [account for account in accounts if account.type in _REAL_TYPES and account.sync_enabled]


def _sync(account_ids: Sequence[str], *, force: bool) -> dict[str, Any]:
    service = deps.get_sync_service()
    results: list[dict[str, Any]] = []
    for account in _sync_accounts(account_ids):
        try:
            run = service.start_sync(account.id, force=force)
        except Exception as exc:  # noqa: BLE001 - el CLI no debe caerse por una cuenta
            results.append(
                {
                    "account": account.id,
                    "status": SyncStatus.FAILED.value,
                    "processed": 0,
                    "inserted": 0,
                    "duplicates": 0,
                    "error_code": type(exc).__name__,
                }
            )
            continue
        if run is None:
            results.append(
                {
                    "account": account.id,
                    "status": SyncStatus.FAILED.value,
                    "processed": 0,
                    "inserted": 0,
                    "duplicates": 0,
                    "error_code": "ACCOUNT_NOT_FOUND",
                }
            )
            continue
        results.append(
            {
                "account": account.id,
                "status": str(run.status),
                "processed": run.processed,
                "inserted": run.inserted,
                "duplicates": run.duplicates,
                "error_code": run.error_code,
            }
        )

    return {
        "accounts": results,
        "inserted": sum(item["inserted"] for item in results),
        "duplicates": sum(item["duplicates"] for item in results),
        "failed": any(item["status"] == SyncStatus.FAILED.value for item in results),
    }


def _pending_ids(limit: int, account_ids: Sequence[str]) -> list[str]:
    messages = deps.get_message_repository()
    if len(account_ids) == 1:
        return messages.pending_ids(limit=limit, account_id=account_ids[0])

    targets = (
        [account.id for account in _real_accounts()]
        if not account_ids
        else list(dict.fromkeys(account_ids))
    )
    if not targets:
        # Instalación solo-demo: se permite analizar los correos ficticios.
        return messages.pending_ids(limit=limit)

    collected: list[str] = []
    for account_id in targets:
        remaining = limit - len(collected)
        if remaining <= 0:
            break
        collected.extend(messages.pending_ids(limit=remaining, account_id=account_id))
    return list(dict.fromkeys(collected))[:limit]


def _provider_summary() -> dict[str, Any]:
    provider = deps.get_active_provider()
    return {
        "id": provider.provider_id.value,
        "is_cloud": bool(provider.is_cloud),
    }


def _job_summary(job: BatchJobView) -> dict[str, Any]:
    return {
        "id": job.id,
        "mode": job.mode,
        "status": job.status,
        "total": job.total,
        "processed": job.processed,
        "analyzed": job.analyzed,
        "failed": job.failed,
        "skipped": job.skipped,
        "error_code": job.error_code,
    }


def _analyze(
    *,
    scope: str,
    message_ids: Sequence[str],
    account_ids: Sequence[str],
    limit: int,
) -> dict[str, Any]:
    provider = _provider_summary()
    if provider["is_cloud"]:
        return {
            "provider": provider,
            "status": "cloud_blocked",
            "error_code": "CLOUD_NOT_ALLOWED_IN_CLI",
            "total": 0,
            "processed": 0,
            "analyzed": 0,
            "failed": 0,
            "skipped": 0,
        }

    if scope == "pending" and account_ids:
        known = {account.id for account in deps.get_account_repository().list()}
        if any(account_id not in known for account_id in account_ids):
            raise CliFailure("account_not_found")
    ids = (
        list(dict.fromkeys(message_ids))
        if scope == "selected"
        else _pending_ids(limit, account_ids)
    )[:limit]
    if not ids:
        return {
            "provider": provider,
            "status": "no_messages" if scope == "selected" else "empty",
            "error_code": "NO_MESSAGES",
            "total": 0,
            "processed": 0,
            "analyzed": 0,
            "failed": 0,
            "skipped": 0,
        }

    service = BatchAnalysisService(deps.demo_analysis_service())
    job = service.start(ids, mode=scope, cloud=False)
    result = service.run(job.id)
    if result is None:  # pragma: no cover - defensa ante un registro perdido
        raise CliFailure("batch_not_found")
    return {"provider": provider, **_job_summary(result)}


def _quota_summary() -> dict[str, Any]:
    snapshot = deps.get_quota_gate().snapshot()
    return {"used": snapshot.used, "limit": snapshot.limit, "period": snapshot.period}


def _analysis_failed(analysis: dict[str, Any] | None) -> bool:
    if analysis is None:
        return False
    return analysis["status"] in {"failed", "cloud_blocked", "no_messages"} or bool(
        analysis["failed"]
    )


def _print_human(payload: dict[str, Any]) -> None:
    print(f"MailBrain CLI · {payload['command']}")

    sync = payload.get("sync")
    if sync is not None:
        if not sync["accounts"]:
            print("Sync: no hay cuentas reales activas.")
        for item in sync["accounts"]:
            print(
                f"Sync {item['account']}: {item['status']} "
                f"(nuevos {item['inserted']}, duplicados {item['duplicates']})"
            )

    analysis = payload.get("analysis")
    if analysis is not None:
        if analysis["status"] == "cloud_blocked":
            print("Análisis: bloqueado. El CLI nunca usa proveedores cloud.")
        elif analysis["status"] == "no_messages":
            print("Análisis: no se indicó ningún correo para la selección.")
        elif analysis["status"] == "empty":
            print("Análisis: no hay correos pendientes.")
        else:
            print(
                f"Análisis: {analysis['status']} · "
                f"{analysis['analyzed']}/{analysis['total']} analizados · "
                f"{analysis['failed']} errores · {analysis['skipped']} omitidos"
            )
            if analysis["error_code"]:
                print(f"Código: {analysis['error_code']}")

    quota = payload["quota"]
    print(f"Cuota: {quota['used']}/{quota['limit']} ({quota['period']})")


def _run(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "sync":
        return {"command": "sync", "sync": _sync(args.account, force=args.force)}

    if args.command == "analyze":
        return {
            "command": "analyze",
            "analysis": _analyze(
                scope=args.scope,
                message_ids=args.message,
                account_ids=[args.account] if args.account else [],
                limit=args.limit,
            ),
        }

    return {
        "command": "run",
        "sync": _sync(args.account, force=args.force),
        "analysis": _analyze(
            scope="pending",
            message_ids=[],
            account_ids=args.account,
            limit=args.limit,
        ),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    setup_logging()
    try:
        _prepare()
        payload = _run(args)
    except CliFailure as exc:
        payload = {
            "command": args.command,
            "error_code": exc.code,
            "quota": _safe_quota(),
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Error: {exc.code}", file=sys.stderr)
        return 2

    payload["quota"] = _safe_quota()
    failed = bool(payload.get("sync", {}).get("failed")) or _analysis_failed(
        payload.get("analysis")
    )
    payload["ok"] = not failed

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_human(payload)
    return 1 if failed else 0


def _safe_quota() -> dict[str, Any]:
    try:
        return _quota_summary()
    except Exception:  # noqa: BLE001 - la salida de error no debe ocultar el fallo original
        return {"used": 0, "limit": 0, "period": ""}


if __name__ == "__main__":
    raise SystemExit(main())
