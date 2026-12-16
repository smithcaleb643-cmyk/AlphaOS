"""Statistics helpers, the unseen-data study (Phase 5), and the report and dashboard builders.

Nothing here checks that a result is favourable.  The tests check that the
machinery reports what the data says, keeps its own rules, and stays offline.
"""
import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

from bjlab import dashboard, holdout, report, stats
from bjlab.manifest import finite, write_json
from bjlab.replay import synth
from bjlab.replay.importer import read_events
from bjlab.replay.report import _STAT_KEYS, analyse, load_rule_sets, replay_streams, run_replay, shoe_matrix
from bjlab.replay.schema import COLUMNS, EVENT_TYPES

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "sample_events.csv"


# ------------------------------------------------------------------ statistics


def test_mean_interval_matches_the_textbook_formula():
    out = stats.mean_ci([1.0, 2.0, 3.0, 4.0, 5.0])
    assert out["n"] == 5 and out["mean"] == 3.0
    assert math.isclose(out["sd"], math.sqrt(2.5))
    assert math.isclose(out["se"], math.sqrt(2.5 / 5))
    assert math.isclose(out["hi"] - out["mean"], stats.Z95 * out["se"])
    assert stats.mean_ci([])["mean"] is None


def test_wilson_interval_known_value():
    out = stats.wilson(50, 100)
    assert math.isclose(out["lo"], 0.40383, abs_tol=1e-4) and math.isclose(out["hi"], 0.59617, abs_tol=1e-4)
    zero = stats.wilson(0, 20)
    assert zero["lo"] == 0.0 and 0.0 < zero["hi"] < 0.2  # never a zero-width interval at the edge
    assert stats.wilson(0, 0)["p"] is None


def test_ratio_of_sums_is_not_the_mean_of_ratios():
    num, den = [1.0, 0.0, 9.0], [1.0, 0.0, 3.0]  # a session with no wagers contributes nothing
    out = stats.ratio_ci(num, den)
    assert math.isclose(out["ratio"], 10.0 / 4.0)
    assert out["lo"] < out["ratio"] < out["hi"]
    assert stats.ratio_ci([0.0, 0.0], [0.0, 0.0])["ratio"] is None  # nothing wagered: no ratio, not a zero


def test_paired_difference_uses_the_pairing():
    rng = np.random.default_rng(1)
    base = rng.normal(0, 10, 4000)
    a, b = base + 0.5 + rng.normal(0, 0.1, 4000), base
    paired = stats.paired_diff(a, b)
    unpaired = stats.two_sample_z(a.mean(), a.std(ddof=1) / math.sqrt(4000), b.mean(), b.std(ddof=1) / math.sqrt(4000))
    assert paired["lo"] > 0.45 and paired["hi"] < 0.55  # shared noise cancels
    assert abs(unpaired["z"]) < abs(paired["z"]) / 10


def test_two_sample_z_and_normal_quantile():
    out = stats.two_sample_z(1.0, 0.3, 0.0, 0.4)
    assert math.isclose(out["se"], 0.5) and math.isclose(out["z"], 2.0)
    assert math.isclose(out["p_two_sided"], 0.0455, abs_tol=1e-4)
    assert math.isclose(stats._norm_ppf(0.975), 1.959964, abs_tol=1e-6)
    assert math.isclose(stats._norm_ppf(0.8), 0.841621, abs_tol=1e-6)


def test_required_sample_size_known_values():
    assert math.isclose(stats.required_n_for_mean(1.0, 1.0), (1.959964 + 0.841621) ** 2, rel_tol=1e-6)
    assert stats.required_n_for_mean(0.0, 1.0) == float("inf")  # no effect can never be confirmed
    n = holdout._n_for_proportion(0.5, 0.6)
    assert 190 < n < 195  # standard one-sample result for 0.5 against 0.6
    assert holdout._n_for_proportion(0.4, 0.4) == float("inf")


def test_cluster_bootstrap_resamples_whole_clusters():
    rng = np.random.default_rng(3)
    # 40 shoes; inside a shoe every round has the same value, so rounds are far from independent
    shoes = [np.full(50, v) for v in rng.normal(0, 1, 40)]

    def stat(cs):
        return float(np.concatenate(cs).mean())

    by_shoe = stats.bootstrap_clusters(shoes, stat, n_boot=600, seed=5)
    rounds = [np.array([v]) for v in np.concatenate(shoes)]
    by_round = stats.bootstrap_clusters(rounds, stat, n_boot=600, seed=5)
    assert (by_shoe["hi"] - by_shoe["lo"]) > 4 * (by_round["hi"] - by_round["lo"])  # treating rounds as independent is overconfident
    assert stats.bootstrap_clusters(shoes, stat, n_boot=600, seed=5) == by_shoe  # same seed, same interval
    assert stats.bootstrap_clusters(shoes[:1], stat)["lo"] is None  # one shoe: no interval


def test_not_a_number_never_reaches_a_result_file(tmp_path):
    obj = {"a": float("nan"), "b": [1.0, float("inf"), np.float64("nan")], "c": np.array([1.0, np.nan]), "d": np.int64(3), "e": "nan"}
    assert finite(obj) == {"a": None, "b": [1.0, None, None], "c": [1.0, None], "d": 3, "e": "nan"}
    write_json(tmp_path / "x.json", obj)
    text = (tmp_path / "x.json").read_text(encoding="utf-8")
    assert "NaN" not in text and "Infinity" not in text
    assert json.loads(text)["a"] is None


# ------------------------------------------------------------- pre-registration


def test_verdict_rule_is_one_sided_and_fixed():
    assert holdout._verdict(0.1, 0.5) == "supported"
    assert holdout._verdict(-0.1, 0.5) == "inconclusive"
    assert holdout._verdict(-0.5, -0.1) == "contradicted"
    assert holdout._verdict(-0.5, -0.1, direction=-1) == "supported"
    assert holdout._verdict(0.1, 0.5, direction=-1) == "contradicted"
    assert holdout._verdict(None, None).startswith("no interval")


def test_hypotheses_and_seeds_are_declared_and_fresh():
    ids = [h["id"] for h in holdout.HYPOTHESES]
    assert len(ids) == len(set(ids)) and {"S1", "S2", "S3", "S4", "R1", "R2", "R3", "N1", "REAL"} <= set(ids)
    for h in holdout.HYPOTHESES:
        assert h["claim"] and h["pass_rule"], h["id"]  # every test states its pass rule in advance
    seeds = set(holdout.FRESH_SEEDS) | {holdout.CROSS_CHECK_SEED}
    assert holdout.EARLIER_SEED not in seeds and len(seeds) == len(holdout.FRESH_SEEDS) + 1
    for profile, _label, _description in holdout.RECORDING_PROFILES:
        assert profile in synth.PROFILES
    assert "negative_control" in [p[0] for p in holdout.RECORDING_PROFILES]


@pytest.fixture(scope="module")
def small_study(tmp_path_factory):
    """The whole Phase 5 study at toy size, written to a temporary results folder."""
    tmp = tmp_path_factory.mktemp("results")
    mp = pytest.MonkeyPatch()
    mp.setattr(holdout, "RESULTS", tmp)
    try:
        res = holdout.run_holdout(False, workers=1, sizes={
            "simulation_sessions_per_seed": 60, "recordings_per_profile": 1, "tables_per_recording": 2, "shoes_per_table": 14,
            "bootstrap_resamples": 100})
    finally:
        mp.undo()
    return res, tmp


def test_study_writes_its_rules_before_it_looks_at_data(small_study):
    res, tmp = small_study
    assert res["mode"] == "custom"
    prereg = json.loads((tmp / "holdout_preregistration_custom.json").read_text(encoding="utf-8"))
    assert prereg["sizes"]["simulation_sessions_per_seed"] == 60
    assert prereg["written_utc"] <= res["created_utc"]
    assert prereg["hypotheses"] == holdout.HYPOTHESES
    assert prereg["frozen_strategy"]["sha256"] == res["preregistration"]["frozen_strategy_sha256"]
    assert prereg["seeds"]["fresh_simulation_seeds"] == list(holdout.FRESH_SEEDS)


def test_study_never_reads_reserved_shoes_while_sealed(small_study):
    res, _ = small_study
    profiles = res["synthetic_recordings"]["profiles"]
    assert [p["profile"] for p in profiles] == [p[0] for p in holdout.RECORDING_PROFILES]
    for p in profiles:
        assert p["sealed_pass"]["rounds_left_sealed"] > 0, p["profile"]
        assert p["sealed_pass"]["holdout_rounds_or_decisions_visible_while_sealed"] == 0, p["profile"]
        assert p["exploration_identical_in_both_passes"] is True, p["profile"]
        assert p["importer_rejections"] == 0, p["profile"]
    assert res["verdicts"]["protocol"]["result"] == "held"


def test_study_reports_real_recordings_as_not_tested(small_study):
    res, _ = small_study
    assert res["real_recordings"]["status"] == "not tested"
    assert res["verdicts"]["REAL"]["result"] == "not tested"
    text = " ".join(res["conclusion"])
    assert "NOT TESTED" in text and "not evidence that a casino game can be beaten" in text
    assert res["size_note"] and "smoke test" in res["size_note"]  # a fast run says it cannot support a conclusion


def test_study_result_is_strict_json_with_every_verdict(small_study):
    res, _ = small_study
    json.dumps(finite(res), allow_nan=False)
    for key in ("S1", "S2", "S3", "S4", "R1", "R2", "R3", "N1", "REAL", "protocol", "cross_check"):
        assert res["verdicts"][key]["result"], key
    plan = res["planning"]
    assert plan and json.dumps(finite(plan), allow_nan=False)


def test_only_the_negative_control_trips_the_impossible_shoe_check(small_study):
    res, _ = small_study
    by_name = {p["profile"]: p for p in res["synthetic_recordings"]["profiles"]}
    for name in ("table_3seats", "six_to_five", "sloppy_player"):
        assert by_name[name]["replay_exclusions"] == 0, name  # genuine shoes are never excluded
    control = by_name["negative_control"]
    assert control["replay_exclusions"] > 0  # its claimed shoes hold more cards than six decks can
    assert control["simulator_cross_check"] is None  # no table deals like that, so there is nothing to compare with


def test_replay_is_compared_with_the_simulator_and_partial_scoring_is_marked(small_study):
    res, _ = small_study
    checks = {c["profile"]: c for c in res["verdicts"]["cross_check"]["checks"]}
    assert checks["table_3seats"]["agreement_expected"] is True
    assert checks["six_to_five"]["agreement_expected"] is True
    assert checks["sloppy_player"]["agreement_expected"] is False  # only rounds the seat played by the tables are scored
    assert res["verdicts"]["cross_check"]["result"].startswith(("agrees", "DISAGREES"))


def test_a_synthetic_file_supplied_as_a_recording_is_not_called_real(tmp_path, monkeypatch):
    monkeypatch.setattr(holdout, "ROOT", tmp_path)
    out = holdout.run_real_recordings([SAMPLE], unlock=False, n_boot=50)
    assert out["status"] == "not tested" and "SYNTHETIC" in out["reason"]
    assert out["files"][0]["synthetic"] is True
    assert out["files"][0]["summary"]["holdout"]["status"] == "sealed"


# -------------------------------------------------------------- replay helpers


def test_shoe_matrix_totals_equal_the_reported_summary():
    imp = read_events(SAMPLE)
    raw = replay_streams(imp, rule_sets=load_rule_sets(None), unlock_holdout=True)
    summary = analyse(raw, imp, unlock_holdout=True, n_boot=50, seed=1)
    col = {k: i for i, k in enumerate(_STAT_KEYS)}
    for split in ("exploration", "holdout"):
        per_shoe, _cal, _reasons = shoe_matrix(raw, split)
        s = summary[split]
        assert per_shoe.shape[0] == s["coverage"]["shoes_with_confirmed_boundary"]
        assert int(per_shoe[:, col["n_sel"]].sum()) == s["coverage"]["selected_rounds_scored"] == s["outcomes"]["selected"]["wagers"]
        net, staked = per_shoe[:, col["net_sel"]].sum(), per_shoe[:, col["n_sel"]].sum()
        assert math.isclose(net, s["outcomes"]["selected"]["net"])
        if staked:
            assert math.isclose(net / staked, s["outcomes"]["selected"]["point"])


def test_every_opening_of_the_reserve_is_logged(tmp_path):
    out = tmp_path / "run"
    log = out / "holdout_unlock_log.jsonl"
    sealed = run_replay(SAMPLE, out, n_boot=20)
    assert not log.exists() and sealed["summary"]["data"]["holdout_openings_before_this_run"] == 0
    first = run_replay(SAMPLE, out, unlock_holdout=True, n_boot=20)
    assert first["summary"]["data"]["holdout_openings_before_this_run"] == 0
    second = run_replay(SAMPLE, out, unlock_holdout=True, n_boot=20, estimator="naive")
    assert second["summary"]["data"]["holdout_openings_before_this_run"] == 1
    third = run_replay(SAMPLE, out, unlock_holdout=True, n_boot=20)
    assert third["summary"]["data"]["holdout_openings_before_this_run"] == 2
    assert third["summary"]["data"]["holdout_opened_earlier_with_other_strategy_or_options"] == 1  # the naive-estimator opening
    assert len(log.read_text(encoding="utf-8").splitlines()) == 3


# ----------------------------------------------------------------- documentation


def test_the_schema_document_example_replays_and_is_scored(tmp_path):
    text = (ROOT / "docs" / "EVENT_SCHEMA.md").read_text(encoding="utf-8")
    example = re.search(r"```\n(table_id,shoe_id.*?)```", text, re.S).group(1)
    csv_path = tmp_path / "example.csv"
    csv_path.write_text(example, encoding="utf-8")
    res = run_replay(csv_path, tmp_path / "out", holdout_fraction=0.0, n_boot=10)
    assert res["manifest"]["synthetic"] is False
    assert res["summary"]["data"]["rows_rejected_by_importer"] == 0
    rows = (tmp_path / "out" / "rounds.csv").read_text(encoding="utf-8").splitlines()
    header, row = rows[0].split(","), rows[1].split(",")
    record = dict(zip(header, row))
    assert record["boundary"] == "confirmed" and record["selected"] == "False"
    assert record["seat_status"] == "scored" and record["net_tenths"] == "10"
    for name in COLUMNS:
        assert f"`{name}`" in text, name
    for name in EVENT_TYPES:
        assert f"`{name}`" in text, name


def test_the_audit_example_document_matches_the_tool(tmp_path):
    res = run_replay(SAMPLE, tmp_path / "out", audit=1, n_boot=10)
    text = (ROOT / "docs" / "AUDIT_EXAMPLE.md").read_text(encoding="utf-8")
    assert res["audit"][0] in text


# ------------------------------------------------------- report and dashboard


def _payload(html: str) -> dict:
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    assert m, "embedded data not found"
    return json.loads(m.group(1))


def test_dashboard_is_one_offline_file(tmp_path):
    out = dashboard.build_dashboard(tmp_path / "d.html")
    html = out.read_text(encoding="utf-8")
    assert "/*__DATA__*/" not in html
    # nothing is fetched: no external script, style sheet, font, image or request
    assert not re.search(r"""(?:src|href)\s*=\s*["'](?:https?:)?//""", html)
    assert not re.search(r"url\(\s*['\"]?https?:", html) and "@import" not in html
    for call in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource"):
        assert call not in html, call
    data = _payload(html)
    assert data["evidence"]["missing"], "the dashboard must say what evidence is missing"
    assert "pretend" in html.lower() and "synthetic" in html.lower()


def test_report_and_dashboard_use_the_same_evidence_statement(tmp_path):
    rep = report.build_report(tmp_path / "REPORT.md").read_text(encoding="utf-8")
    data = _payload(dashboard.build_dashboard(tmp_path / "d.html").read_text(encoding="utf-8"))
    for line in data["evidence"]["missing"]:
        assert line in rep
    assert "nan" not in rep.lower().replace("financial", "")
    assert "pretend money" in rep and "Nothing here measures a real table" in rep


def test_builders_say_not_run_when_there_are_no_results(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "RESULTS", tmp_path / "none")
    monkeypatch.setattr(dashboard, "RESULTS", tmp_path / "none")
    rep = report.build_report(tmp_path / "REPORT.md").read_text(encoding="utf-8")
    assert rep.count("Not run") >= 3 and "No saved test run" in rep
    data = _payload(dashboard.build_dashboard(tmp_path / "d.html").read_text(encoding="utf-8"))
    assert "reproduction" not in data and "stress" not in data and "holdout" not in data
    assert data["evidence"]["unverified"]


# ------------------------------------------------------------------ offline only


def test_the_package_has_no_network_or_automation_code():
    """Pretend money, completed recordings, local files: nothing in the package can reach a table or an account."""
    banned = re.compile(
        r"^\s*(?:import|from)\s+(socket|ssl|http|urllib|requests|httpx|aiohttp|websocket|websockets|ftplib|smtplib|"
        r"selenium|playwright|pyautogui|webbrowser|telnetlib|xmlrpc)\b", re.M)
    for path in sorted((ROOT / "bjlab").rglob("*.py")):
        found = banned.findall(path.read_text(encoding="utf-8"))
        assert not found, f"{path.name} imports {found}"
    core_src = (ROOT / "core" / "bjcore.cpp").read_text(encoding="utf-8")
    for header in ("<sys/socket.h>", "<winsock", "<curl/", "<netinet/"):
        assert header not in core_src


# ------------------------------------------------- negative-control follow-up


def _study_with_n1(result: str) -> dict:
    interval = {"result": "supported", "estimate": 0.0125, "lo": 0.0028, "hi": 0.0224, "shoes": 20000}
    return {"verdicts": {"N1": {"result": result, "first_card_effect": dict(interval, result="inconclusive"), "selected_minus_not_selected": interval}}}


def test_no_followup_sentence_when_the_control_raised_no_alarm():
    quiet = _study_with_n1("as required: no effect found")
    assert report.n1_alarm(quiet) is False and report.followup_sentence(quiet, None) is None
    assert report.n1_alarm(None) is False


def test_an_alarm_without_a_followup_is_reported_as_open():
    alarm = _study_with_n1("UNEXPECTED: an effect appeared where none exists")
    text = report.followup_sentence(alarm, None)
    assert report.n1_alarm(alarm) is True
    assert "+0.0125" in text and "No follow-up has been run" in text and "caution" in text


def test_a_followup_never_replaces_the_original_result():
    alarm = _study_with_n1("UNEXPECTED: an effect appeared where none exists")
    block = {"recordings": 640, "engine_scoring": {"selected_minus_other": {"diff": 0.001, "lo": -0.002, "hi": 0.004}}}
    for verdict in ("chance: on four times as much new data the interval includes zero", "FAULT SUSPECTED: the interval on new recordings excludes zero"):
        text = report.followup_sentence(alarm, {"followup_new_recordings": block, "verdict": verdict})
        assert "+0.0125" in text and "[+0.0028, +0.0224]" in text  # the alarm itself is always restated
        assert verdict in text and "The original result stands as reported" in text


@pytest.mark.full
def test_followup_script_scores_every_round_as_the_generator_did(tmp_path):
    import subprocess
    import sys

    out = tmp_path / "quick.json"
    script = ROOT / "studies" / "negative_control_followup.py"
    proc = subprocess.run([sys.executable, str(script), "--quick", "--workers", "2", "--out", str(out)], capture_output=True, text=True, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stderr
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["verdict"].startswith("quick run")  # a toy run never issues a verdict
    for key in ("study_recordings_with_ground_truth", "followup_new_recordings"):
        block = res[key]
        assert block["scored_rounds_where_engine_and_ground_truth_disagree"] == 0
        assert block["impossible_shoe_exclusions"] > 0
        assert block["engine_scoring"]["selected"]["n"] > 0
