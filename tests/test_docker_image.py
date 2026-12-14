"""The Docker image on a Linux host (098): the library folder that Docker makes for a bind mount belongs to root, and
with docker-compose.yml's `user: root` the server must still save into it. Builds the image, so it runs only with
LAMINA_DOCKER=1 on Linux (the docker job in .github/workflows/test.yml), where a bind folder keeps the owner that
Docker gives it."""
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


def docker(*args, check=True):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


@pytest.fixture(scope="module")
def image():
    tag = "lamina:test-098"
    subprocess.run(["docker", "build", "-q", "-t", tag, str(ROOT)], check=True)
    yield tag
    docker("rmi", "-f", tag, check=False)


@pytest.fixture
def start(image):
    """Starts the image on a library folder; the name of the container and, once the server answers, its library."""
    names = []

    def run(folder, *options, answer=True):
        names.append(f"lamina-test-{uuid.uuid4().hex[:8]}")
        docker("run", "-d", "--name", names[-1], "-e", "LAMINA_LIBRARY=/library", "-v", f"{folder}:/library", *options, image)
        for _ in range(60 if answer else 0):
            library = docker("exec", names[-1], "python", "-c", LIBRARY_API, check=False)
            if library.returncode == 0:
                return names[-1], json.loads(library.stdout)
            time.sleep(1)
        assert not answer, docker("logs", names[-1], check=False).stderr
        return names[-1], None

    yield run
    for name in names:
        docker("rm", "-f", name, check=False)


def test_user_root_gives_the_folder_docker_made_to_lamina(start, tmp_path):
    folder = tmp_path / "lamina-projects"   # not there: Docker makes it, as root

    name, library = start(folder, "--user", "root")                    # as docker-compose.yml starts it

    assert library["problem"] == ""                                     # its probe is a write: side file, then removed
    assert folder.stat().st_uid == 1000
    assert docker("exec", name, "grep", "^Uid:", "/proc/1/status").stdout.split()[1:] == ["1000"] * 4   # not root
    assert "/library belonged to root and was empty: given to user 1000" in docker("logs", name).stdout


def test_a_folder_with_files_in_it_is_left_alone(image, start, tmp_path):
    folder = tmp_path / "lamina-projects"   # Docker makes it as root, with a file in it: someone's folder
    docker("run", "--rm", "--user", "root", "--entrypoint", "sh", "-v", f"{folder}:/library", image, "-c", "touch /library/theirs")

    name, library = start(folder, "--user", "root")

    assert folder.stat().st_uid == 0
    assert "give the folder to user 1000" in library["problem"]


def test_without_user_root_nothing_changes(start, tmp_path):
    folder = tmp_path / "lamina-projects"

    name, library = start(folder)                                       # the image's own user, as in 0.4.3

    assert folder.stat().st_uid == 0
    assert "give the folder to user 1000" in library["problem"]


def test_cap_drop_stops_with_the_fix(start, tmp_path):
    name, _ = start(tmp_path / "lamina-projects", "--user", "root", "--cap-drop", "ALL", answer=False)

    assert docker("wait", name).stdout.strip() == "1"
    assert "Remove  user: root  from the compose file" in docker("logs", name).stderr
