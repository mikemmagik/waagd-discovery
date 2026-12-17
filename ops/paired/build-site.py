"""Build an isolated Site harness from committed, explicitly allowed files only."""

import argparse
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("site", type=Path)
parser.add_argument("site_sha")
parser.add_argument("tag")
parser.add_argument("--platform", choices=["linux/amd64", "linux/arm64"], required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]


def export(repo: Path, dest: Path, files: list[str]) -> None:
    with subprocess.Popen(
        ["git", "archive", "HEAD", "--", *files], cwd=repo, stdout=subprocess.PIPE
    ) as process:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                if member.isdir():
                    continue
                if (
                    not member.isfile()
                    or member.name.startswith("/")
                    or ".." in Path(member.name).parts
                ):
                    raise ValueError("unsafe build input")
                archive.extract(member, dest, filter="data")
        if process.wait():
            raise RuntimeError("git archive failed")


if (
    subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.site, text=True).strip()
    != args.site_sha
):
    raise ValueError("wrong Site revision")
with TemporaryDirectory(dir=root / "ops") as build:
    context = Path(build)
    export(
        args.site,
        context,
        [
            "package.json",
            "package-lock.json",
            "astro.config.mjs",
            "tsconfig.json",
            "src",
            "public",
            "worker",
            "db/migrations",
            "shared",
            "automation/discovery/satire.ts",
        ],
    )
    export(root, context, ["ops/paired"])
    (context / "ops/paired").rename(context / "paired")
    subprocess.run(
        [
            "docker",
            "build",
            "--platform",
            args.platform,
            "-t",
            args.tag,
            "-f",
            "paired/Dockerfile",
            ".",
        ],
        check=True,
        cwd=context,
    )
