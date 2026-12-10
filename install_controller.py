"""Install or remove only our marked suffix, preserving the existing controller."""

import argparse
import hashlib
import tempfile
from pathlib import Path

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
    default = (
        Path.home()
        / ".wine/drive_c/users/leb/Documents/Image-Line/FL Studio/Settings/Hardware/FLStudioMCP/device_FLStudioMCP.py"
    )
    path = (args.test_controller or default).resolve(strict=True)
    if args.test_controller and path == default.resolve():
        parser.error("Test mode cannot target the production controller")
    before = path.read_bytes()
    after = build(before, args.remove, bool(args.test_controller))
    if after == before:
        print("Already current", path)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(after)
    tmp = Path(f.name)
    try:
        tmp.chmod(path.stat().st_mode & 0o777)
        if path.read_bytes() != before:
            raise RuntimeError("Controller changed during install")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    print("Updated", path, "— takes effect on controller reload or next FL launch")


if __name__ == "__main__":
    main()
