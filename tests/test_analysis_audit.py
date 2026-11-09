"""The v2 analysis-plane audit (``shared/analysis/audit.py``) and the
refresh driver's decision (``shared/analysis/refresh.py``), pure: the
classification over hand-built facts, the version stamps, the chat-call
estimate, the boot hint, the table, and which datasets a refresh touches.
No database — the Postgres leg is ``tests/test_analysis_refresh.py``."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("sqlalchemy")
os.environ.setdefault("DB_LOCAL", "true")
os.environ.setdefault("AUTH_SECRET", "local-test-secret")

from shared.analysis import versions  # noqa: E402
from shared.analysis.audit import (  # noqa: E402
    PLACEHOLDER_METHOD,
    AuditFacts,
    DatasetRow,
    LayoutFacts,
    SpaceFacts,
    TopicSetFacts,
    classify,
    estimate_chat_calls,
    estimate_top_down_nodes,
    format_table,
    parse_producers,
    stale_hint_message,
    stale_summary,
)
from shared.analysis.refresh import RefreshOptions, decide, pinned_settings  # noqa: E402


# ── fixtures ────────────────────────────────────────────────────────────


def _row(**over):
    base = dict(
        id=461,
        name="Daily Show clips",
        slug="daily-show",
        status="complete",
        data_type="sheet",
        public=True,
        settings={"engine": "v2", "topic_mode": "top_down"},
    )
    base.update(over)
    return DatasetRow(**base)


def _space(configured=True, provider="openai", dims=1536):
    return SpaceFacts(id=1, provider=provider, model="text-embedding-3-small", dims=dims, provider_configured=configured)


def _layout(method="umap", version=versions.LAYOUT_VERSION, generation=2):
    params = {"fitted_units": 7454}
    if version is not None:
        params[versions.LAYOUT_STAMP_KEY] = version
    return LayoutFacts(id=5, generation=generation, method=method, state="promoted", params=params)


def _set(producer="top_down", state="ready", generation=1, method="hdbscan", version=versions.TOPIC_PRODUCER_VERSION, **over):
    params = {"method": method, "clusters": 12, "nodes": 40, "levels": 3}
    if version is not None:
        params[versions.TOPIC_STAMP_KEY] = version
    fields = dict(id=9, producer=producer, state=state, generation=generation, params=params, node_count=40, levels=3, suffixed_labels=0)
    fields.update(over)
    return TopicSetFacts(**fields)


def _facts(**over):
    base = dict(
        dataset=_row(),
        item_count=7454,
        space=_space(),
        layout=_layout(),
        topic_sets=[_set()],
        active_jobs=0,
        extraction_misses=0,
        adapter_type="upload",
        umap_available=True,
        projection_method="umap",
        selected_producers=("top_down",),
    )
    base.update(over)
    return AuditFacts(**base)


# ── version stamps ──────────────────────────────────────────────────────


def test_stamps_are_integers_above_the_implicit_placeholder_version():
    assert versions.IMPLICIT_VERSION == 1
    assert versions.TOPIC_PRODUCER_VERSION >= 2
    assert versions.LAYOUT_VERSION >= 2
    assert versions.stamp_topic_params({"method": "hdbscan"}) == {
        "method": "hdbscan",
        "producer_version": versions.TOPIC_PRODUCER_VERSION,
    }
    assert versions.stamp_layout_params(None) == {"layout_version": versions.LAYOUT_VERSION}


def test_unstamped_or_unreadable_params_read_as_the_implicit_version():
    assert versions.topic_producer_version(None) == 1
    assert versions.topic_producer_version({"method": PLACEHOLDER_METHOD}) == 1
    assert versions.topic_producer_version({"producer_version": "junk"}) == 1
    assert versions.topic_producer_version({"producer_version": "2"}) == 2
    assert versions.layout_version({"fitted_units": 3}) == 1
    assert versions.layout_version({"layout_version": 2}) == 2


# ── classification ──────────────────────────────────────────────────────


def test_a_fully_stamped_dataset_is_current():
    audit = classify(_facts())
    assert audit.classification == "current"
    assert audit.flags == []
    assert audit.needs_refresh is False
    assert audit.engine == "v2" and audit.live is False


def test_legacy_datasets_are_listed_and_skipped():
    audit = classify(_facts(dataset=_row(settings={})))
    assert audit.classification == "legacy"
    assert audit.needs_refresh is False
    assert audit.estimated_chat_calls == {"total": 0}


def test_pca_layout_is_stale_when_umap_is_available_and_not_pinned():
    audit = classify(_facts(layout=_layout(method="pca", version=None, generation=1)))
    assert audit.classification == "stale_layout"
    assert audit.flags == ["stale_layout"]
    assert audit.needs_refresh
    assert any("a new fit would be umap" in r for r in audit.reasons)


def test_pca_layout_pinned_to_pca_is_not_stale():
    facts = _facts(
        dataset=_row(settings={"engine": "v2", "projection_method": "pca"}),
        layout=_layout(method="pca", version=None, generation=1),
        projection_method="pca",
    )
    audit = classify(facts)
    assert "stale_layout" not in audit.flags
    assert audit.classification == "current"
    # The missing stamp is reported, not acted on.
    assert any("carries no layout_version stamp" in r for r in audit.reasons)


def test_pca_layout_without_umap_installed_is_not_stale():
    audit = classify(_facts(layout=_layout(method="pca", version=None), umap_available=False, projection_method="pca"))
    assert "stale_layout" not in audit.flags


def test_missing_layout_with_items_is_stale_layout():
    audit = classify(_facts(layout=None))
    assert audit.flags == ["stale_layout"]
    assert "no promoted item layout" in audit.reasons


def test_placeholder_top_down_set_is_stale_topics_with_the_suffix_count():
    placeholder = _set(method=PLACEHOLDER_METHOD, version=None, params={"method": PLACEHOLDER_METHOD, "k": 50, "mid_dims": 30}, node_count=50, levels=1, suffixed_labels=30)
    audit = classify(_facts(topic_sets=[placeholder]))
    assert audit.classification == "stale_topics"
    assert audit.flags == ["stale_topics"]
    assert any("placeholder producer (kmeans_mid_dim, k=50" in r for r in audit.reasons)
    assert any("30 of 50 labels end in a ' (n)' collision suffix" in r for r in audit.reasons)


def test_unstamped_parity_shaped_set_is_stale_topics():
    audit = classify(_facts(topic_sets=[_set(version=None)]))
    assert audit.flags == ["stale_topics"]
    assert any("carries no producer_version stamp" in r for r in audit.reasons)


def test_older_stamp_is_stale_topics():
    audit = classify(_facts(topic_sets=[_set(version=versions.TOPIC_PRODUCER_VERSION - 1)]))
    assert audit.flags == ["stale_topics"]
    assert any(f"producer_version {versions.TOPIC_PRODUCER_VERSION - 1} (current {versions.TOPIC_PRODUCER_VERSION})" in r for r in audit.reasons)


def test_only_the_latest_ready_set_per_producer_counts():
    retired_placeholder = _set(id=1, state="retired", method=PLACEHOLDER_METHOD, version=None)
    current = _set(id=2, generation=2)
    audit = classify(_facts(topic_sets=[retired_placeholder, current]))
    assert audit.classification == "current"
    assert audit.latest_ready("top_down").id == 2


def test_selected_producer_without_a_ready_set_is_missing_producer():
    failed = _set(state="failed", params={"method": "hdbscan", "error": "RuntimeError: boom"})
    audit = classify(_facts(topic_sets=[failed]))
    assert audit.classification == "missing_producer"
    assert any("no ready topic set (last build failed: RuntimeError: boom)" in r for r in audit.reasons)


def test_both_producers_selected_judges_each():
    audit = classify(_facts(selected_producers=("top_down", "bottom_up"), extraction_misses=100))
    assert audit.flags == ["missing_producer"]
    assert any(r.startswith("bottom_up: selected but no ready topic set") for r in audit.reasons)
    assert audit.estimated_chat_calls["bottom_up"] == 110


def test_one_item_dataset_is_not_missing_a_producer():
    audit = classify(_facts(item_count=1, topic_sets=[]))
    assert "missing_producer" not in audit.flags


def test_a_ready_set_the_resolver_does_not_select_is_reported_not_flagged():
    audit = classify(_facts(topic_sets=[_set(), _set(id=11, producer="bottom_up", method="extraction")]))
    assert audit.classification == "current"
    assert any("bottom_up: has a ready set but the current resolver does not select it" in r for r in audit.reasons)


def test_not_complete_or_active_jobs_is_busy_and_never_needs_refresh():
    busy_status = classify(_facts(dataset=_row(status="updating"), layout=_layout(method="pca")))
    assert busy_status.classification == "busy"
    assert "stale_layout" in busy_status.flags
    assert busy_status.needs_refresh is False
    busy_jobs = classify(_facts(active_jobs=3))
    assert busy_jobs.classification == "busy"
    assert "3 queued/running job(s)" in busy_jobs.reasons


def test_bottom_up_without_a_provider_key_is_blocked_top_down_alone_is_not():
    blocked = classify(_facts(space=_space(configured=False), selected_producers=("top_down", "bottom_up")))
    assert blocked.classification == "blocked"
    assert blocked.needs_refresh is False
    assert any("has no API key configured here" in r for r in blocked.reasons)
    fine = classify(_facts(space=_space(configured=False), selected_producers=("top_down",)))
    assert "blocked" not in fine.flags


def test_unknown_key_state_is_reported_not_blocked():
    audit = classify(_facts(space=_space(configured=None), selected_producers=("top_down", "bottom_up")))
    assert "blocked" not in audit.flags
    assert any("could not tell whether provider" in r for r in audit.reasons)


def test_stale_topics_outranks_stale_layout_in_the_headline():
    audit = classify(_facts(layout=_layout(method="pca"), topic_sets=[_set(version=None)]))
    assert audit.classification == "stale_topics"
    assert set(audit.flags) == {"stale_layout", "stale_topics"}


def test_live_sources_are_marked_by_adapter_or_legacy_data_type():
    assert classify(_facts(adapter_type="git")).live is True
    assert classify(_facts(adapter_type="upload", dataset=_row(data_type="live_folder"))).live is True
    assert classify(_facts(adapter_type="generate")).live is False


def test_to_dict_is_json_shaped():
    import json

    doc = classify(_facts()).to_dict()
    json.dumps(doc)
    assert doc["layout"]["layout_version"] == versions.LAYOUT_VERSION
    assert doc["topic_sets"][0]["producer_version"] == versions.TOPIC_PRODUCER_VERSION
    assert doc["needs_refresh"] is False


# ── estimates ───────────────────────────────────────────────────────────


def test_top_down_estimate_follows_the_hierarchy_rule():
    assert estimate_top_down_nodes(1) == 0
    assert estimate_top_down_nodes(36) == 4  # √18 ≈ 4 top clusters, depth 1
    big = estimate_top_down_nodes(7454)
    assert 50 <= big <= 7454  # 50 top clusters, three levels
    assert estimate_top_down_nodes(1000, {"kmeans_k": 5}) == 49  # 5 + 12.5 + 31.25, two sub-levels


def test_chat_call_estimate_uses_the_current_set_when_it_is_a_parity_set():
    facts = _facts(selected_producers=("top_down", "bottom_up"), extraction_misses=12)
    calls = estimate_chat_calls(facts)
    assert calls["top_down"] == 60  # 40 nodes × 1.5
    assert calls["bottom_up"] == 22
    assert calls["total"] == 82
    placeholder = _facts(topic_sets=[_set(method=PLACEHOLDER_METHOD, version=None, node_count=50)])
    assert estimate_chat_calls(placeholder)["top_down"] > 60  # estimated from size, not the placeholder


# ── boot hint + table ───────────────────────────────────────────────────


def test_boot_hint_counts_stale_v2_datasets_and_names_the_make_target():
    audits = [
        classify(_facts()),
        classify(_facts(dataset=_row(id=455), topic_sets=[_set(version=None)])),
        classify(_facts(dataset=_row(id=3, settings={}))),
    ]
    summary = stale_summary(audits)
    assert summary == {
        "v2_total": 2,
        "stale": 1,
        "stale_ids": [455],
        "by_classification": {"current": 1, "stale_topics": 1},
    }
    message = stale_hint_message(summary)
    assert "1 of 2 v2 dataset(s)" in message and "ids 455" in message
    assert "make audit-analysis" in message and "nothing is refreshed automatically" in message
    assert stale_hint_message({"stale": 0, "v2_total": 2}) is None


def test_table_lists_every_dataset_with_reasons_and_a_summary_line():
    text = format_table([classify(_facts(topic_sets=[_set(version=None)])), classify(_facts(dataset=_row(id=3, settings={})))])
    assert "461" in text and "stale_topics" in text and "legacy" in text
    assert "carries no producer_version stamp" in text
    assert text.rstrip().endswith("1 need a refresh (ids 461)")


def test_parse_producers_orders_and_validates():
    assert parse_producers(None) is None
    assert parse_producers("bottom_up,top_down") == ["bottom_up", "top_down"]
    assert parse_producers("top_down") == ["top_down"]
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        parse_producers("sideways")


# ── the refresh decision ────────────────────────────────────────────────


def test_decide_refreshes_only_stale_unblocked_complete_datasets():
    opts = RefreshOptions(ids=[461])
    assert decide(classify(_facts()), opts) == ("skip", "current")
    assert decide(classify(_facts(topic_sets=[_set(version=None)])), opts) == ("refresh", "stale_topics")
    assert decide(classify(_facts(layout=_layout(method="pca"), topic_sets=[])), opts) == (
        "refresh",
        "stale_layout, missing_producer",
    )
    assert decide(classify(_facts(dataset=_row(settings={})), ), opts)[0] == "skip"
    busy = decide(classify(_facts(dataset=_row(status="processing"), topic_sets=[])), opts)
    assert busy[0] == "skip" and busy[1].startswith("busy: status is 'processing'")
    blocked = decide(classify(_facts(space=_space(configured=False), selected_producers=("top_down", "bottom_up"), topic_sets=[])), opts)
    assert blocked[0] == "skip" and blocked[1].startswith("blocked:")


def test_an_errored_dataset_without_active_jobs_is_refreshable_not_busy():
    # A build that exhausted its retries parks the dataset in 'error' with
    # nothing queued: the refresh is its recovery, so it must not be skipped.
    errored = classify(_facts(dataset=_row(status="error"), selected_producers=("top_down", "bottom_up")))
    assert "busy" not in errored.flags
    assert errored.classification == "missing_producer"
    assert errored.needs_refresh is True
    assert any(r.startswith("status is 'error'") for r in errored.reasons)
    assert decide(errored, RefreshOptions(ids=[456])) == ("refresh", "missing_producer")
    # ... current sets, errored row (a failed finalize): still recovered.
    assert decide(classify(_facts(dataset=_row(status="error"))), RefreshOptions(ids=[456])) == (
        "refresh",
        "status is 'error'",
    )
    # ... but jobs still in flight (a retry in backoff) keep it busy.
    retrying = classify(_facts(dataset=_row(status="error"), active_jobs=2))
    assert retrying.classification == "busy"
    assert decide(retrying, RefreshOptions(ids=[456]))[0] == "skip"


def test_the_default_wait_outlasts_a_long_bottom_up_build():
    from shared.analysis.refresh import DEFAULT_TIMEOUT_SECONDS

    assert RefreshOptions(ids=[1]).timeout_seconds == DEFAULT_TIMEOUT_SECONDS >= 4 * 3600


def test_decide_skips_live_sources_unless_asked():
    stale_live = classify(_facts(adapter_type="git", topic_sets=[_set(version=None)]))
    action, why = decide(stale_live, RefreshOptions(ids=[461]))
    assert action == "skip" and "include_live=1" in why
    assert decide(stale_live, RefreshOptions(ids=[461], include_live=True)) == ("refresh", "stale_topics")


def test_decide_force_rebuilds_a_current_dataset_but_never_a_busy_one():
    assert decide(classify(_facts()), RefreshOptions(ids=[461], force=True)) == ("refresh", "forced (analysis is current)")
    assert decide(classify(_facts(active_jobs=1)), RefreshOptions(ids=[461], force=True))[0] == "skip"


def test_decide_needs_a_frozen_space_and_two_items():
    assert decide(classify(_facts(space=_space(dims=0), topic_sets=[])), RefreshOptions(ids=[1]))[1] == "no frozen embedding space to rebuild from"
    assert decide(classify(_facts(item_count=1, topic_sets=[], layout=None)), RefreshOptions(ids=[1]))[0] == "skip"


def test_options_need_a_selection():
    with pytest.raises(ValueError):
        RefreshOptions().validate()
    RefreshOptions(public=True).validate()


def test_pinned_settings_normalises_through_the_schema_and_clears_topic_mode():
    out = pinned_settings({"engine": "v2", "topic_mode": "top_down", "copied_from": {"id": 1}}, ["bottom_up", "top_down"])
    assert out == {"engine": "v2", "copied_from": {"id": 1}, "topic_methods": ["bottom_up", "top_down"]}
    with pytest.raises(Exception):
        pinned_settings({}, ["sideways"])
