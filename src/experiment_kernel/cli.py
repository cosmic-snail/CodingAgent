"""Fail-closed command line entry points for portable experiment declarations.

The module deliberately has no HTTP adapter or deployment implementation.  A
reviewed local/fake runtime can be supplied by an embedding application (and
the acceptance tests); the stock executable only validates declarations.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Callable, Optional, Sequence, TextIO
from urllib.parse import urlparse

from .contracts import CapabilityError, SchemaError
from .spec import ExperimentSpec, load_experiment_spec
from .targets import TargetRegistry


RuntimeFactory = Callable[[Optional[ExperimentSpec], TargetRegistry, argparse.Namespace], Any]


class _ArgumentParseError(ValueError):
    pass


class _ArgumentParser(argparse.ArgumentParser):
    """Route parse failures through ``main`` instead of process-global stderr."""
    def error(self, message: str) -> None:
        raise _ArgumentParseError(self.format_usage().rstrip() + "\n" + self.prog + ": error: " + message)


def _parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(prog="experiment-kernel")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--spec", required=True)
    validate.add_argument("--inventory", required=True)
    run = commands.add_parser("run")
    run.add_argument("--spec", required=True)
    run.add_argument("--inventory", required=True)
    run.add_argument("--artifacts", required=True)
    run.add_argument("--ledger", required=True)
    resume = commands.add_parser("resume")
    resume.add_argument("--run-id", required=True)
    resume.add_argument("--inventory", required=True)
    resume.add_argument("--artifacts", required=True)
    resume.add_argument("--ledger", required=True)
    return parser


def _logical_bindings(spec: ExperimentSpec, registry: TargetRegistry) -> list[str]:
    """Check inventory IDs only; this must not call target health/prepare APIs."""
    lines = []
    for role in ("generation", "evaluation", "training"):
        target_id = getattr(spec.targets, role)
        if target_id is None:
            lines.append(role + ": null")
            continue
        target = registry.resolve(target_id)
        if target.target_kind != role:
            raise SchemaError("target %s is not a %s target" % (target_id, role))
        lines.append(role + ": " + target_id)
    return lines


def _unregistered_runtime(spec: Optional[ExperimentSpec], registry: TargetRegistry, args: argparse.Namespace) -> Any:
    """Refuse execution before constructing or contacting an inventory target."""
    raise CapabilityError(
        "execution is disabled: register a reviewed fake/local runtime; remote targets require "
        "deployment receipts and approval-token references"
    )


def _authorize_bindings(registry: TargetRegistry, bindings: Sequence[Any]) -> None:
    """Require explicit approval for remote bindings after standard preflight."""
    for binding in bindings:
        target = registry.resolve(binding.target_id)
        mode = getattr(target, "execution_mode", "remote")
        hostname = urlparse(binding.endpoint).hostname
        local = hostname in {"localhost", "127.0.0.1", "::1"}
        if mode == "fake_local":
            if not local:
                raise CapabilityError("fake_local target must use a loopback endpoint")
            continue
        if mode != "remote" or not getattr(target, "approval_token_env", None):
            raise CapabilityError("remote target requires an approval_token_env reference")
        if not getattr(target, "receipt_declared", False) or binding.receipt.bundle_digest != binding.bundle.digest:
            raise CapabilityError("remote target requires a declared matching deployment receipt")


def main(argv: Optional[Sequence[str]] = None, *, runtime_factory: Optional[RuntimeFactory] = None,
         stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None) -> int:
    """Run the CLI, returning a process-style exit status without remote effects."""
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except _ArgumentParseError as exc:
        print(str(exc), file=stderr)
        return 2
    except SystemExit as exc:
        return int(exc.code)
    try:
        registry = TargetRegistry.from_inventory(args.inventory)
        if args.command == "validate":
            spec = load_experiment_spec(args.spec)
            bindings = _logical_bindings(spec, registry)
            print("spec_digest: " + spec.source_digest, file=stdout)
            for line in bindings:
                print(line, file=stdout)
            return 0
        factory = runtime_factory or _unregistered_runtime
        if args.command == "run":
            spec = load_experiment_spec(args.spec)
            _logical_bindings(spec, registry)
            prepared = registry.preflight(spec)
            _authorize_bindings(registry, tuple(binding for binding in
                (prepared.generation, prepared.evaluation, prepared.training) if binding is not None))
            run_id = factory(spec, registry, args).run()
        else:
            _authorize_bindings(registry, registry.preflight_all())
            run_id = factory(None, registry, args).resume(args.run_id)
        if not isinstance(run_id, str) or not run_id:
            raise SchemaError("reviewed runtime returned an invalid run_id")
        print("run_id: " + run_id, file=stdout)
        return 0
    except (CapabilityError, SchemaError, OSError, ValueError) as exc:
        print("error: " + str(exc), file=stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
