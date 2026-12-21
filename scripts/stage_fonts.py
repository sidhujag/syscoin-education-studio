"""Stage reviewed, redistributable fonts for the private call renderer."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile

# Debian bookworm, architecture independent. No package scripts run at build
# time. Every selected font keeps its upstream copyright and licensing file.
PACKAGES = {
    "fonts-noto-core_20201225-1_all.deb": "58f4f0bb6720f919f92096b3508e1412a0f1544424ade6c5b5bf1eb694dd64ba",
    "fonts-noto-cjk_20220127+repack1-1_all.deb": "4a2515eb6db3978b897fef9709ed0d2b1f4c6c4df4d83d6c4ef65f71f1b1f502",
    "fonts-noto-color-emoji_2.042-0+deb12u1_all.deb": "a5ab0f69c7938423862320d9aca5dd187b3fd879d6a9a57dd52e17c3fa8d2751",
}


def stage(source, output):
    """Copy only font files and licenses into an unpublished staging directory."""
    for name, digest in PACKAGES.items():
        package = source / name
        if (package.is_symlink() or not package.is_file() or package.stat().st_size > 64 * 1024 * 1024
                or sha256(package.read_bytes()).hexdigest() != digest):
            raise SystemExit(f"Expected the pinned Debian package {name} ({digest}).")
        data = subprocess.check_output(["ar", "p", str(package.resolve()), "data.tar.xz"])
        dest = output / name.partition("_")[0]
        dest.mkdir(parents=True)
        dest.chmod(0o755)
        with tarfile.open(fileobj=BytesIO(data), mode="r:xz") as archive:
            for entry in archive:
                item = Path(entry.name)
                if not entry.isfile():
                    continue
                if item.is_relative_to("usr/share/fonts") and item.suffix in (".ttf", ".ttc", ".otf"):
                    path = dest / item.name
                elif item == Path("usr/share/doc") / dest.name / "copyright":
                    path = dest / "copyright"
                else:
                    continue
                with path.open("xb") as out:
                    out.write(archive.extractfile(entry).read())
                path.chmod(0o644)
        if not (dest / "copyright").is_file() or len(list(dest.iterdir())) < 2:
            raise SystemExit(f"Incomplete font set in {name}.")
    output.chmod(0o755)
