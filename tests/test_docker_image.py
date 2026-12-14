"""The Docker image on a Linux host (098): the library folder that Docker makes for a bind mount belongs to root, and
the server must still save into it. Builds the image, so it runs only with LAMINA_DOCKER=1 on Linux (the docker job
in .github/workflows/test.yml), where a bind folder keeps the owner that Docker gives it."""
import json
import os
import pathlib
import subprocess
import sys
import time
import uuid

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("LAMINA_DOCKER") != "1" or sys.platform != "linux",
                                reason="builds the Docker image: set LAMINA_DOCKER=1, on Linux")
ROOT = pathlib.Path(__file__).resolve().parent.parent
LIBRARY_API = "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/library').read().decode())"


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(scope="module")
def image():
    tag = "lamina:test-098"
    subprocess.run(["docker", "build", "-q", "-t", tag, str(ROOT)], check=True)
    yield tag
    subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)


@pytest.fixture
def start(image):
    names = []

    def run(folder, *options):
        names.append(f"lamina-test-{uuid.uuid4().hex[:8]}")
        docker("run", "-d", "--name", names[-1], "-e", "LAMINA_LIBRARY=/library", "-v", f"{folder}:/library", *options, image)
        for _ in range(60):
            answer = subprocess.run(["docker", "exec", names[-1], "python", "-c", LIBRARY_API], capture_output=True, text=True)
            if answer.returncode == 0:
                return names[-1], json.loads(answer.stdout)
            time.sleep(1)
        raise AssertionError(subprocess.run(["docker", "logs", names[-1]], capture_output=True, text=True).stderr)

    yield run
    for name in names:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_a_folder_docker_made_is_saved_into(image, start, tmp_path):
    folder = tmp_path / "lamina-projects"   # not there: Docker makes it, as root, with a root file in it
    docker("run", "--rm", "--user", "root", "--entrypoint", "sh", "-v", f"{folder}:/library", image, "-c", "touch /library/keep")
    assert folder.stat().st_uid == 0

    name, library = start(folder)

    assert library["problem"] == ""                                     # its probe is a write: side file, then removed
    assert folder.stat().st_uid == 1000
    assert (folder / "keep").stat().st_uid == 0                         # the folder only, never the files in it
    assert docker("exec", name, "grep", "^Uid:", "/proc/1/status").split()[1:] == ["1000"] * 4   # the server is not root


def test_a_user_set_in_compose_still_starts(start, tmp_path):
    name, library = start(tmp_path / "lamina-projects", "--user", "1000:1000")   # no root: the folder stays root's

    assert "give the folder to user 1000" in library["problem"]
