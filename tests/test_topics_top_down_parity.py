"""The v2 top-down producer's parity with the legacy stage (ADR-072 §5.1
follow-up): the pure pieces, no database.

What regressed on the first v2 maps, and what each test pins:

* every cluster of a repetitive-title corpus came back as the collection's
  own name ("the daily show segments", 19 times) — the prompt now strips
  the shared title boilerplate, carries the body lead rather than the
  title again, names the dataset so the model does not, and lists the
  labels already taken;
* a duplicate answer went straight to a " (2)" suffix — it is re-prompted
  first, and a merely word-overlapping answer is re-prompted too;
* the first eight members by id were the sample — it is the members
  nearest the cluster's raw-space centroid;
* the HDBSCAN knobs, k-means k and hierarchy depth were ignored — they
  resolve dataset tier → AI Settings → defaults, and HDBSCAN builds the
  hierarchy the legacy ``ClusterLabel`` levels carried;
* the layout was always PCA — a new fit is UMAP where umap-learn is
  installed unless a tier pins otherwise.
"""

import importlib
import math

import pytest

pytest.importorskip("sqlalchemy")
np = pytest.importorskip("numpy")


class _Mods:
    @property
    def td(self):
        return importlib.import_module("shared.analysis.topics_top_down")

    @property
    def projection(self):
        return importlib.import_module("shared.analysis.projection")


mods = _Mods()


@pytest.fixture(autouse=True)
def _no_deployment_tier(monkeypatch):
    """The AI Settings tier is a database read; stand it in explicitly."""
    monkeypatch.setattr(mods.td, "_deployment_settings", lambda: {})
    monkeypatch.delenv("LATENTLAB_PROJECTION_METHOD", raising=False)
    yield


# ── title boilerplate ────────────────────────────────────────────────────

DAILY_SHOW_TITLES = [
    "Sharon McMahon - The Important Distinction Between Bias and Lies | The Daily Social Distancing Show",
    "US Hits 500K COVID Deaths & People Will Do Anything for a Vaccine | The Daily Social Distancing Show",
    "Ted Cruz's Photo Op & Texans' Extreme Electric Bills | The Daily Social Distancing Show",
    "CP Time: The History of Black Journalists | The Daily Social Distancing Show",
    "The GOP Is Actively Working to Restrict Voting in Key States | The Daily Social Distancing Show",
    "CP Time - The Chitlin' Circuit",
    "Bloomberg and The Legacy of Stop-and-Frisk - Between the Scenes",
    "Jordan Klepper Fingers the Pulse | The Daily Show",
]


def test_title_boilerplate_is_the_segment_most_titles_share():
    td = mods.td
    found = td.title_boilerplate(DAILY_SHOW_TITLES)
    assert found == ["the daily social distancing show"]
    stripped = td.strip_title_boilerplate(DAILY_SHOW_TITLES[0], found)
    assert "Daily Social Distancing" not in stripped
    assert "Sharon McMahon" in stripped and "Bias and Lies" in stripped
    # A title with nothing but boilerplate keeps itself; one without any
    # separator is untouched.
    assert td.strip_title_boilerplate("The Daily Social Distancing Show", found) == "The Daily Social Distancing Show"
    assert td.strip_title_boilerplate("CP Time - The Chitlin' Circuit", found) == "CP Time - The Chitlin' Circuit"


def test_title_boilerplate_needs_a_real_majority_of_multi_segment_titles():
    td = mods.td
    # Distinct multi-segment titles share nothing.
    assert td.title_boilerplate(["a - b", "c - d", "e - f", "g - h"]) == []
    # Too few titles to call anything boilerplate.
    assert td.title_boilerplate(["x | show", "y | show"]) == []
    # Single-segment titles are never boilerplate and do not dilute the share.
    titles = ["alpha", "beta", "gamma"] + [f"clip {i} | show" for i in range(4)]
    assert td.title_boilerplate(titles) == ["show"]


# ── samples ───────────────────────────────────────────────────────────────


def test_samples_are_the_members_nearest_the_centroid_not_the_first_ids():
    td = mods.td
    # Ten points: eight tightly around (1, 0), two far outliers at low ids.
    V = np.array([[0.0, 1.0], [-1.0, 0.0]] + [[1.0, 0.01 * i] for i in range(8)])
    picked = td.nearest_to_centroid(V, list(range(10)), 3)
    assert set(picked) <= set(range(2, 10))  # the outliers (ids 0 and 1) are never sampled
    assert len(picked) == 3
    # A small cluster is sampled whole, in id order.
    assert td.nearest_to_centroid(V, [4, 2, 7], 10) == [4, 2, 7]


# ── prompt ────────────────────────────────────────────────────────────────

SAMPLES = [
    {"title": "Ted Cruz's Photo Op", "text": "Ted Cruz flew to Cancun while Texans froze"},
    {"title": "Texans' Extreme Electric Bills", "text": "Some Texans got $16,000 power bills after the storm"},
]


def test_prompt_frames_the_collection_lists_taken_labels_and_shows_leads():
    td = mods.td
    prompt = td._label_prompt(
        SAMPLES,
        False,
        {
            "item_type": "YouTube clips of The Daily Show",
            "description": "YouTube clips of The Daily Show",
            "cluster_size": 143,
            "existing_labels": {"covid vaccine rollout", "voting rights"},
        },
    )
    assert "2 representative samples from ONE cluster of 143 YouTube clips of The Daily Show" in prompt
    assert "do not name the collection" in prompt
    assert '"covid vaccine rollout", "voting rights"' in prompt
    assert "MUST be completely different" in prompt
    assert "- Ted Cruz's Photo Op: Ted Cruz flew to Cancun" in prompt
    assert '{"label": "<label>"}' in prompt
    # Without taken labels, no avoidance clause; the lead is capped.
    plain = td._label_prompt([{"title": "t", "text": "x" * 2000}], False, {})
    assert "Already used" not in plain
    assert "x" * td.LEAD_TEXT_CHARS in plain and "x" * (td.LEAD_TEXT_CHARS + 1) not in plain


def test_clean_label_normalises_like_the_legacy_labeller():
    td = mods.td
    assert td._clean_label('  "Trump Indictment Coverage."  ') == "trump indictment coverage"
    assert td._clean_label("**label: Covid-19 Vaccines**") == "covid-19 vaccines"
    assert td._clean_label("1. voting rights | elections") == "voting rights"
    assert td._clean_label("one two three four five six") == "one two three four"
    assert td._clean_label("Unclear theme") == ""
    assert td._clean_label(None) == ""


# ── labelling loop ────────────────────────────────────────────────────────


def _labeller(answers, calls):
    """A seam that records (samples, context) and replays ``answers``."""
    answers = list(answers)

    def _fn(samples, context=None):
        calls.append((samples, context or {}))
        return answers.pop(0) if answers else "fallback label"

    return _fn


def test_duplicate_answers_are_reprompted_with_the_taken_labels_before_any_suffix(monkeypatch):
    td = mods.td
    calls = []
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["daily show segments", "ted cruz texas freeze"], calls))
    seen = {"daily show segments"}
    label = td.label_cluster(SAMPLES, {"item_type": "clip"}, seen, fallback="cluster 2")
    assert label == "ted cruz texas freeze"
    assert len(calls) == 2
    # Both asks carried the taken labels; the re-ask too.
    assert calls[0][1]["existing_labels"] == ["daily show segments"]
    assert calls[1][1]["existing_labels"] == ["daily show segments"]
    assert seen == {"daily show segments", "ted cruz texas freeze"}


def test_word_overlapping_answers_count_as_duplicates_for_reprompting(monkeypatch):
    td = mods.td
    assert td.is_similar_label("daily show interviews", {"daily show segments"})
    assert td.is_similar_label("voting", {"voting rights"})  # substring
    assert not td.is_similar_label("trump indictment coverage", {"daily show segments"})
    calls = []
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["daily show interviews", "celebrity guests"], calls))
    seen = {"daily show segments"}
    assert td.label_cluster(SAMPLES, {}, seen, fallback="cluster 2") == "celebrity guests"
    assert len(calls) == 2


def test_suffix_is_the_last_resort_after_the_reprompt_budget(monkeypatch):
    td = mods.td
    calls = []
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["same"] * 10, calls))
    seen = {"same"}
    assert td.label_cluster(SAMPLES, {}, seen, fallback="cluster 2") == "same (2)"
    assert len(calls) == 1 + td.MAX_RELABEL_ATTEMPTS
    # A merely similar label is kept clean once the budget is spent (legacy):
    calls.clear()
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["same thing"] * 10, calls))
    assert td.label_cluster(SAMPLES, {}, {"same"}, fallback="cluster 3") == "same thing"


def test_blank_answers_take_the_per_cluster_fallback(monkeypatch):
    td = mods.td
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["", ""], []))
    seen = set()
    assert td.label_cluster(SAMPLES, {}, seen, fallback="cluster 1") == "cluster 1"
    assert td.label_cluster(SAMPLES, {}, seen, fallback="cluster 2") == "cluster 2"


def test_a_one_argument_seam_still_works(monkeypatch):
    """Older tests monkeypatch ``_llm_label_cluster`` with ``lambda samples``."""
    td = mods.td
    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: f"cluster of {len(samples)}")
    assert td.label_cluster(SAMPLES, {"item_type": "x"}, set(), fallback="f") == "cluster of 2"


# ── settings ──────────────────────────────────────────────────────────────


def test_settings_resolve_dataset_then_deployment_then_defaults(monkeypatch):
    td = mods.td
    monkeypatch.setattr(
        td, "_deployment_settings",
        lambda: {"clustering_methods": ["kmeans"], "kmeans_k": "4", "topdown_sample_size": 6},
    )
    resolved = td.resolve_topdown_settings({"hdbscan_min_samples": 9, "clustering_method": "hdbscan"})
    assert resolved["clustering_methods"] == ["hdbscan"]  # dataset's singular key wins
    assert resolved["hdbscan_min_samples"] == 9  # dataset
    assert resolved["kmeans_k"] == "4" and resolved["topdown_sample_size"] == 6  # deployment
    assert resolved["cluster_selection_method"] == "eom"  # default
    assert resolved["topdown_cluster_space"] == "auto"
    # An explicit k forces k-means whatever the method list says.
    forced = td.resolve_topdown_settings({"kmeans_n_clusters": 3, "clustering_methods": ["hdbscan"]})
    assert forced["kmeans_n_clusters"] == 3
    assert td._clustering_method(forced) == "kmeans"


def test_min_cluster_size_and_depth_follow_the_legacy_rules():
    td = mods.td
    assert td.compute_min_cluster_size(100, 5) == 5  # floor
    assert td.compute_min_cluster_size(600, 5) == 30
    assert td.compute_min_cluster_size(7454, 5) == 50  # cap
    assert td.compute_hierarchy_depth(6) == 1
    assert td.compute_hierarchy_depth(500) == 2
    assert td.compute_hierarchy_depth(7454) == 3
    assert td.compute_hierarchy_depth(10 ** 7) == 4
    assert td._max_depth({"topdown_hierarchy_depth": 2}, 7454) == 2
    assert td._max_depth({"topdown_hierarchy_depth": "auto"}, 7454) == 3


def test_hdbscan_builds_a_hierarchy_and_attaches_noise():
    """The legacy mechanism: a sub-blob too small to be a cluster of the
    WHOLE map (min_cluster_size is a percentage of n) becomes one inside
    its island, where the percentage is of the island alone."""
    td = mods.td
    pytest.importorskip("hdbscan")
    rng = np.random.RandomState(0)
    # Two islands far apart, each five sub-blobs of 20 points on a ring,
    # plus three stray points halfway between the islands.
    islands = []
    for cx in (0.0, 12.0):
        for k in range(5):
            angle = 2 * math.pi * k / 5
            islands.append(
                rng.normal((cx + math.cos(angle), math.sin(angle)), 0.07, size=(20, 2))
            )
    strays = np.array([[6.0, 0.0], [6.1, 0.1], [5.9, -0.1]])
    X = np.vstack(islands + [strays])
    settings = td.resolve_topdown_settings(
        {"clustering_methods": ["hdbscan"], "hdbscan_min_cluster_size_pct": 15,
         "hdbscan_min_samples": 5, "topdown_hierarchy_depth": 2, "topdown_min_subcluster_size": 20}
    )
    # 15% of 203 points = 30 > a 20-point sub-blob: the islands are the
    # top-level clusters; 15% of one island (100) = 15 < 20: it splits.
    tree, info = td.build_cluster_tree(X, settings, "hdbscan")
    assert info["method"] == "hdbscan"
    assert info["min_cluster_size"] == 30
    top = [n for n in tree if n["depth"] == 0]
    assert len(top) == 2, info
    # Every point, strays included, sits in exactly one top-level cluster.
    covered = sorted(i for n in top for i in n["indices"])
    assert covered == list(range(len(X)))
    # Each island splits into its sub-blobs at depth 1, under its parent.
    subs = [n for n in tree if n["depth"] == 1]
    assert len(subs) == 10, [len(n["indices"]) for n in subs]
    assert all(n["parent"] in {t["key"] for t in top} for n in subs)
    for sub in subs:
        parent = next(t for t in top if t["key"] == sub["parent"])
        assert set(sub["indices"]) <= set(parent["indices"])
    assert info["levels"] == 2
    # A depth of 1 keeps the islands whole.
    flat, flat_info = td.build_cluster_tree(
        X, {**settings, "topdown_hierarchy_depth": 1}, "hdbscan"
    )
    assert flat_info["levels"] == 1 and len(flat) == 2


def test_noise_points_join_their_nearest_cluster():
    td = mods.td
    X = np.array([[0.0, 0.0], [0.1, 0.0], [5.0, 5.0], [5.1, 5.0], [4.0, 4.5], [0.3, 0.2]])
    labels, noise = td._attach_noise(X, np.array([0, 0, 1, 1, -1, -1]))
    assert noise == 2
    assert labels.tolist() == [0, 0, 1, 1, 1, 0]
    # All noise (HDBSCAN found nothing): one cluster of everything.
    labels, noise = td._attach_noise(X, np.array([-1] * 6))
    assert noise == 6 and set(labels.tolist()) == {0}


def test_kmeans_honours_an_explicit_k_and_never_builds_a_hierarchy():
    td = mods.td
    rng = np.random.RandomState(1)
    X = np.vstack([rng.normal(loc, 0.1, size=(30, 2)) for loc in ((0, 0), (5, 5), (0, 5))])
    settings = td.resolve_topdown_settings({"kmeans_n_clusters": 3, "topdown_hierarchy_depth": 3})
    tree, info = td.build_cluster_tree(X, settings, "kmeans")
    assert info["method"] == "kmeans" and info["k"] == 3 and info["levels"] == 1
    assert sorted(len(n["indices"]) for n in tree) == [30, 30, 30]
    # kmeans_k = auto picks k by silhouette (3 clear blobs → 3).
    auto = td.resolve_topdown_settings({"clustering_methods": ["kmeans"], "kmeans_k": "auto"})
    pytest.importorskip("sklearn")
    _, info = td.build_cluster_tree(X, auto, "kmeans")
    assert info["k"] == 3


def test_cluster_space_is_the_layout_only_when_it_is_umap():
    td = mods.td

    class _P:
        def __init__(self, method):
            self.method = method

    pts = {1: (0, 0), 2: (1, 1)}
    assert td._choose_cluster_space("auto", _P("umap"), pts, 2) == "layout"
    assert td._choose_cluster_space("auto", _P("pca"), pts, 2) == "mid_dim"
    assert td._choose_cluster_space("auto", None, {}, 2) == "mid_dim"
    assert td._choose_cluster_space("layout", _P("pca"), pts, 2) == "layout"
    assert td._choose_cluster_space("layout", _P("umap"), {1: (0, 0)}, 2) == "mid_dim"  # incomplete layout
    assert td._choose_cluster_space("mid_dim", _P("umap"), pts, 2) == "mid_dim"


# ── projection method ─────────────────────────────────────────────────────


def test_projection_method_resolves_tiers_then_umap_where_installed(monkeypatch):
    pj = mods.projection

    # Patch the module's own seam, not ``shared.ai_client.settings``: in a
    # whole-suite run another file may have swapped that module for a stub.
    monkeypatch.setattr(pj, "_deployment_settings", lambda: {})
    assert pj.resolve_projection_method({}, available=True) == "umap"
    assert pj.resolve_projection_method({}, available=False) == "pca"
    assert pj.resolve_projection_method({"projection_method": "pca"}, available=True) == "pca"
    # A pinned umap without the library degrades to pca instead of failing.
    assert pj.resolve_projection_method({"projection_method": "umap"}, available=False) == "pca"
    monkeypatch.setattr(pj, "_deployment_settings", lambda: {"projection_method": "pca"})
    assert pj.resolve_projection_method({}, available=True) == "pca"
    assert pj.resolve_projection_method({"projection_method": "umap"}, available=True) == "umap"
    monkeypatch.setattr(pj, "_deployment_settings", lambda: {})
    monkeypatch.setenv("LATENTLAB_PROJECTION_METHOD", "pca")
    assert pj.resolve_projection_method({}, available=True) == "pca"


def test_umap_params_default_to_the_legacy_reducer():
    pj = mods.projection
    assert pj.UMAP_DEFAULT_PARAMS == {"metric": "cosine", "n_neighbors": 15, "min_dist": 0.1, "random_state": 42}
    assert math.isclose(pj.UMAP_DEFAULT_PARAMS["min_dist"], 0.1)


# ── The prompt's taken-label list stays bounded ──────────────────────

def test_prompt_lists_a_bounded_relevant_subset_of_the_taken_labels():
    td = mods.td
    taken = {f"topic number {i:04d}" for i in range(1500)} | {"texas power outage", "cancun photo"}
    listed = td.prompt_labels(taken, SAMPLES)
    assert len(listed) == td.MAX_PROMPT_LABELS
    # The labels that share words with the samples are the ones kept.
    assert "texas power outage" in listed and "cancun photo" in listed
    assert listed == sorted(listed) == td.prompt_labels(taken, SAMPLES)
    # A collided label is always listed, even when it shares no word.
    assert "zebra migration" in td.prompt_labels(taken | {"zebra migration"}, SAMPLES, must=["zebra migration"])
    # Under the cap nothing is dropped.
    assert td.prompt_labels({"b", "a"}, SAMPLES) == ["a", "b"]


def test_a_large_build_never_sends_every_label(monkeypatch):
    td = mods.td
    calls: list = []
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["brand new subject"], calls))
    seen = {f"topic number {i:04d}" for i in range(1500)}
    assert td.label_cluster(SAMPLES, {}, seen, fallback="f") == "brand new subject"
    assert len(calls[0][1]["existing_labels"]) == td.MAX_PROMPT_LABELS
    assert len(td._label_prompt(SAMPLES, False, calls[0][1])) < 4000


def test_reprompt_names_the_label_the_answer_collided_with(monkeypatch):
    td = mods.td
    calls: list = []
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["zebra migration", "storm aftermath"], calls))
    seen = {f"topic number {i:04d}" for i in range(1500)} | {"zebra migration routes"}
    assert td.label_cluster(SAMPLES, {}, seen, fallback="f") == "storm aftermath"
    assert "zebra migration routes" not in calls[0][1]["existing_labels"]
    assert "zebra migration routes" in calls[1][1]["existing_labels"]


def test_avoid_scopes_the_near_duplicate_check_but_not_exact_uniqueness(monkeypatch):
    td = mods.td
    calls: list = []
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["delta flight alerts"], calls))
    seen = {"delta flight offers", "holiday cards"}
    # The near-duplicate is a distant cousin (not in ``avoid``): accepted, one call.
    assert td.label_cluster(SAMPLES, {}, seen, fallback="f", avoid={"holiday cards"}) == "delta flight alerts"
    assert len(calls) == 1
    # An exact duplicate anywhere in the build is still re-prompted, then suffixed.
    calls.clear()
    monkeypatch.setattr(td, "_llm_label_cluster", _labeller(["holiday cards"] * 5, calls))
    assert td.label_cluster(SAMPLES, {}, seen, fallback="f", avoid=set()) == "holiday cards (2)"
    assert len(calls) == 1 + td.MAX_RELABEL_ATTEMPTS


def test_labels_beside_a_node_are_the_top_layer_its_ancestors_and_its_siblings():
    td = mods.td
    parent_of = {"0": None, "1": None, "0_0": "0", "0_1": "0", "1_0": "1", "0_0_0": "0_0", "0_0_1": "0_0"}
    children_of: dict = {}
    for key, parent in parent_of.items():
        children_of.setdefault(parent, []).append(key)
    labels = {k: f"label {k}" for k in parent_of if k != "0_0_1"}
    beside = td._labels_beside("0_0_1", parent_of, children_of, labels)
    assert beside == {"label 0", "label 1", "label 0_0", "label 0_0_0"}  # no cousins (0_1, 1_0)
    assert td._labels_beside("1", parent_of, children_of, labels) == {"label 0"}
