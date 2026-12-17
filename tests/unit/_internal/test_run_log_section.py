"""Tests for run log sections (``StarClient.section``)."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from hamilton_venus import build_section_tree
from hamilton_venus.config import RunLogConfig, SdkConfig
from hamilton_venus.star_client import StarClient


@pytest.fixture()
def config() -> SdkConfig:
    return SdkConfig(base_url="http://test:42400")


@pytest.fixture(autouse=True)
def mock_async_star_class():
    with patch("hamilton_venus._internal._base_instrument_client._AsyncInstrumentClient") as cls:
        instance = cls.return_value
        instance.start = AsyncMock()
        instance.stop = AsyncMock()
        yield cls


def _client(config: SdkConfig, tmp_path: Path) -> StarClient:
    return StarClient(config, auto_connect=False, run_log=RunLogConfig(enabled=True, output_dir=str(tmp_path)))


def _sections(directory: Path) -> list[tuple[str, dict]]:
    (final,) = [f for f in directory.glob("*.json") if not f.name.endswith(".meta.json")]
    log = json.loads(final.read_text(encoding="utf-8"))["log"]
    return [(e["type"], e["payload"]) for e in log if e["type"] in ("section_start", "section_end")]


def test_nested_sections_record_tree_and_status(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star, star.section("Sample Preparation", plate="P1"):
        with star.section("Lysis"):
            pass
        with star.section("Binding"):
            pass

    entries = _sections(tmp_path)
    assert [(kind, p["name"]) for kind, p in entries] == [
        ("section_start", "Sample Preparation"),
        ("section_start", "Lysis"),
        ("section_end", "Lysis"),
        ("section_start", "Binding"),
        ("section_end", "Binding"),
        ("section_end", "Sample Preparation"),
    ]
    starts = {p["name"]: p for kind, p in entries if kind == "section_start"}
    root_id = starts["Sample Preparation"]["section_id"]
    assert starts["Sample Preparation"]["parent_id"] is None
    assert starts["Sample Preparation"]["depth"] == 0
    assert starts["Sample Preparation"]["metadata"] == {"plate": "P1"}
    assert starts["Lysis"]["parent_id"] == root_id
    assert starts["Binding"]["parent_id"] == root_id
    assert starts["Lysis"]["depth"] == 1
    assert starts["Lysis"]["section_id"] != starts["Binding"]["section_id"]
    assert all(p["status"] == "completed" for kind, p in entries if kind == "section_end")


def test_exception_marks_every_open_section_failed_and_propagates(config: SdkConfig, tmp_path: Path) -> None:
    with (
        pytest.raises(RuntimeError, match="pump stalled"),
        _client(config, tmp_path) as star,
        star.section("Outer"),
        star.section("Inner"),
    ):
        raise RuntimeError("pump stalled")

    ends = {p["name"]: p for kind, p in _sections(tmp_path) if kind == "section_end"}
    for name in ("Outer", "Inner"):
        assert ends[name]["status"] == "failed"
        assert ends[name]["error_type"] == "RuntimeError"
        assert ends[name]["error_message"] == "pump stalled"


def test_decorator_records_each_call(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star:

        @star.section("Wash")
        def wash(cycles: int) -> int:
            return cycles * 2

        with star.section("Run"):
            assert wash(1) == 2
            assert wash(2) == 4

    starts = [p for kind, p in _sections(tmp_path) if kind == "section_start"]
    run_id = starts[0]["section_id"]
    washes = [p for p in starts if p["name"] == "Wash"]
    assert len(washes) == 2
    assert all(p["parent_id"] == run_id for p in washes)
    assert washes[0]["section_id"] != washes[1]["section_id"]


def test_sections_in_other_threads_do_not_nest_under_each_other(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star, star.section("Main"):
        worker = threading.Thread(target=lambda: star.section("Worker").__enter__().__exit__(None, None, None))
        worker.start()
        worker.join()

    starts = {p["name"]: p for kind, p in _sections(tmp_path) if kind == "section_start"}
    assert starts["Worker"]["parent_id"] is None
    assert starts["Worker"]["depth"] == 0


def test_sections_of_two_clients_are_independent(config: SdkConfig, tmp_path: Path) -> None:
    first_dir, second_dir = tmp_path / "a", tmp_path / "b"
    with (
        _client(config, first_dir) as first,
        _client(config, second_dir) as second,
        first.section("A"),
        second.section("B"),
    ):
        pass

    (b_start,) = [p for kind, p in _sections(second_dir) if kind == "section_start"]
    assert b_start["parent_id"] is None


def test_section_without_run_log_is_a_no_op(config: SdkConfig) -> None:
    with StarClient(config, auto_connect=False, run_log=False) as star, star.section("Quiet") as section:
        assert section.section_id is not None
    assert section.section_id is None


def test_section_cannot_be_reentered_while_open(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star:
        section = star.section("Once")
        with section, pytest.raises(RuntimeError, match="already open"):
            section.__enter__()


@pytest.mark.parametrize("name", ["", "   ", None])
def test_section_name_is_required(config: SdkConfig, name: object) -> None:
    star = StarClient(config, auto_connect=False, run_log=False)
    with pytest.raises(ValueError, match="non-empty"):
        star.section(name)  # type: ignore[arg-type]


def _by_name(directory: Path, kind: str) -> dict[str, dict]:
    return {p["name"]: p for k, p in _sections(directory) if k == kind}


def test_failure_records_traceback(config: SdkConfig, tmp_path: Path) -> None:
    def stall() -> None:
        raise RuntimeError("pump stalled")

    with pytest.raises(RuntimeError), _client(config, tmp_path) as star, star.section("Mixing"):
        stall()

    assert "in stall" in _by_name(tmp_path, "section_end")["Mixing"]["traceback"][-1]


def test_async_decorator_covers_the_awaited_body(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star:

        @star.section("Async")
        async def run() -> None:
            with star.section("Child"):
                await asyncio.sleep(0)
            raise RuntimeError("late")

        with pytest.raises(RuntimeError, match="late"):
            asyncio.run(run())

    starts = _by_name(tmp_path, "section_start")
    assert starts["Child"]["parent_id"] == starts["Async"]["section_id"]
    assert _by_name(tmp_path, "section_end")["Async"]["status"] == "failed"


def test_generator_decorator_covers_iteration_and_early_close(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star:

        @star.section("Gen")
        def items() -> Iterator[int]:
            with star.section("Child"):
                yield 1
                yield 2

        generator = items()
        assert next(generator) == 1
        generator.close()

    starts = _by_name(tmp_path, "section_start")
    assert starts["Child"]["parent_id"] == starts["Gen"]["section_id"]
    assert [p["status"] for k, p in _sections(tmp_path) if k == "section_end"] == ["completed", "completed"]


def test_async_generator_is_rejected(config: SdkConfig) -> None:
    star = StarClient(config, auto_connect=False, run_log=False)

    async def items() -> AsyncIterator[int]:
        yield 1

    with pytest.raises(TypeError, match="async generator"):
        star.section("Gen")(items)


def test_sections_closed_out_of_order_do_not_leak(config: SdkConfig, tmp_path: Path) -> None:
    with _client(config, tmp_path) as star:
        first, second = star.section("First"), star.section("Second")
        first.__enter__()
        second.__enter__()
        first.__exit__(None, None, None)
        with star.section("Inside second"):
            pass
        second.__exit__(None, None, None)
        with star.section("After"):
            pass

    starts = _by_name(tmp_path, "section_start")
    assert starts["Inside second"]["parent_id"] == starts["Second"]["section_id"]
    assert starts["After"]["parent_id"] is None


def test_metadata_may_use_any_name_and_any_value(config: SdkConfig, tmp_path: Path) -> None:
    circular: list = []
    circular.append(circular)
    with _client(config, tmp_path) as star:
        with star.section("Any", name="n", self="s", path=Path("a"), wells={1: {"x"}}, sample_token="secret"):
            pass
        with star.section("Circular", loop=circular):
            pass

    starts = _by_name(tmp_path, "section_start")
    assert starts["Any"]["metadata"] == {
        "name": "n", "self": "s", "path": "a", "wells": {"1": ["x"]}, "sample_token": "[REDACTED]",
    }
    assert starts["Circular"]["metadata"] == {"_unserializable": "RecursionError"}


@pytest.mark.parametrize("text", ["x" * 5000, "µ" * 5000])
def test_oversized_details_keep_the_section(config: SdkConfig, tmp_path: Path, text: str) -> None:
    run_log = RunLogConfig(enabled=True, output_dir=str(tmp_path), max_payload_bytes=1000)
    star = StarClient(config, auto_connect=False, run_log=run_log)
    with pytest.raises(RuntimeError), star, star.section("Big", blob=text):
        raise RuntimeError(text)

    assert _by_name(tmp_path, "section_start")["Big"]["metadata"]["_truncated"] is True
    assert _by_name(tmp_path, "section_end")["Big"]["status"] == "failed"


def test_build_section_tree(config: SdkConfig, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError), _client(config, tmp_path) as star, star.section("Prep", plate="P1"):
        with star.section("Lysis"):
            star._run_log.record("WebAPI", "Out", "command_request", {"command_id": "a", "action_name": "asp"})
            response = {"id": "a", "returnCode": 0, "returnStatus": "Success"}
            star._run_log.record("WebAPI", "In", "command_response", response)
        with star.section("Mixing"):
            raise RuntimeError("pump stalled")

    (final,) = tmp_path.glob("*.json")
    tree = build_section_tree(json.loads(final.read_text(encoding="utf-8")))
    json.dumps(tree)
    assert tree["status"] == "failed"
    (prep,) = tree["children"]
    lysis, mixing = prep["children"]
    assert prep["metadata"] == {"plate": "P1"}
    assert lysis["status"] == "completed"
    assert [(c["command"], c["status"]) for c in lysis["children"]] == [("asp", "completed")]
    assert mixing["error"]["type"] == "RuntimeError"
    assert mixing["error"]["traceback"]


def test_build_section_tree_of_damaged_log() -> None:
    def entry(kind: str, **payload: object) -> dict:
        return {"type": kind, "timestamp": "t", "payload": payload}

    tree = build_section_tree({"log": [
        None, {"type": "section_start"}, entry("section_start", name="no id"),
        entry("section_start", section_id=1, parent_id=None, name="Killed"),
        entry("command_request", command_id="a", action_name="asp"),
        entry("section_end", section_id=2, parent_id=1, name="Lost start", status="completed"),
        entry("section_start", section_id=3, parent_id=99, name="Lost parent"),
    ]})
    killed, orphan = tree["children"]
    assert tree["status"] == killed["status"] == orphan["status"] == "incomplete"
    assert [c["status"] for c in killed["children"]] == ["no_response", "completed"]
    assert build_section_tree({})["children"] == []
