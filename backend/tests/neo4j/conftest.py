"""Neo4j 발행기 시험이 함께 쓰는 일회용 컨테이너 (pytest -m neo4j tests/neo4j).

포트를 무작위로 127.0.0.1 에만 열고 시험이 끝나면 지운다. 사용자의 실제 Neo4j(OPMS 의 compose)에는 닿지 않는다.
컨테이너는 세션에 하나다. 시험마다 DB 를 비우고 시작하는 것은 각 모듈의 `graph` fixture 가 한다.
"""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator

import pytest
from neo4j import Driver, GraphDatabase

IMAGE = "neo4j:5.26.32-community"  # OPMS docker-compose.yml 의 neo4j 와 같은 버전


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8")


@pytest.fixture(scope="session")
def bolt_uri() -> Iterator[str]:
    if shutil.which("docker") is None or _docker("info").returncode != 0:
        pytest.skip("Docker 를 쓸 수 없다")
    name = f"onto-pdm-publish-{uuid.uuid4().hex[:8]}"
    started = _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::7687", "-e", "NEO4J_AUTH=none", IMAGE)
    assert started.returncode == 0, started.stderr
    try:
        port = _docker("port", name, "7687/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        uri = f"bolt://127.0.0.1:{port}"
        deadline = time.time() + 150
        while True:
            try:
                with GraphDatabase.driver(uri) as d:
                    d.verify_connectivity()
                break
            except Exception:  # noqa: BLE001 - 아직 뜨는 중
                if time.time() > deadline:
                    raise
                time.sleep(2)
        yield uri
    finally:
        _docker("rm", "-f", name)


@pytest.fixture(scope="session")
def driver(bolt_uri: str) -> Iterator[Driver]:
    with GraphDatabase.driver(bolt_uri) as d:
        yield d
