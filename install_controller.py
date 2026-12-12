"""Install the bundled FL controller or update its marked FL Live extension."""

import argparse
import hashlib
import tempfile
from pathlib import Path

from fl_live.paths import settings_directory

ROOT = Path(__file__).resolve().parent
MARK = b"\n# BEGIN FL LIVE MCP "
END = b"# END FL LIVE MCP\n"
BASE = "4d370a7aad971f1b2dc9aafd7f0dd50b933d279fe3b5a7242d2c67bf459c42ea"


def build(original, remove=False, test=False):
    base, marker, old = original.partition(MARK)
    if marker:
        digest, _, body = old.partition(b"\n")
        if hashlib.sha256(body).hexdigest().encode() != digest or not body.endswith(
            END
        ):
            raise ValueError(
                "Locally modified extension. Reconcile before replacing it."
            )
    if remove:
        return base
    if not test and hashlib.sha256(base).hexdigest() != BASE:
        raise ValueError(
            "Unexpected controller base. Review compatibility before installation."
        )
    body = (
        b"\n".join(
            (ROOT / "controller" / n).read_bytes()
            for n in ("live.py", "studio.py", "notes.py")
        )
        + b"\n"
        + END
    )
    result = base + MARK + hashlib.sha256(body).hexdigest().encode() + b"\n" + body
    compile(result, "device_FLStudioMCP.py", "exec")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remove", action="store_true")
    parser.add_argument(
        "--test-controller",
        type=Path,
        help="Explicit disposable test controller with alternate pairing",
    )
    args = parser.parse_args()
    if args.test_controller:
        path = args.test_controller.resolve(strict=True)
        production = Path.home() / ".wine/drive_c/users"
        if path.is_relative_to(production.resolve()) or any(
            path == existing.resolve()
            for existing in production.glob(
                "*/Documents/Image-Line/FL Studio/Settings/Hardware/FLStudioMCP/device_FLStudioMCP.py"
            )
        ):
            parser.error("Test mode cannot target the production controller")
    else:
        path = settings_directory() / "Hardware/FLStudioMCP/device_FLStudioMCP.py"
    try:
        before = path.read_bytes()
    except FileNotFoundError:
        if args.test_controller:
            raise
        if args.remove:
            print("No controller installed", path)
            return
        before = None
    source = (
        (ROOT / "controller/device_base.py").read_bytes() if before is None else before
    )
    after = build(source, args.remove, bool(args.test_controller))
    if after == before:
        print("Already current", path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(after)
    tmp = Path(f.name)
    try:
        current = path.read_bytes() if path.exists() else None
        if current != before:
            raise RuntimeError("Controller changed during install")
        tmp.chmod(0o644 if before is None else path.stat().st_mode & 0o777)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    print("Updated", path, "— takes effect on controller reload or next FL launch")


if __name__ == "__main__":
    main()
