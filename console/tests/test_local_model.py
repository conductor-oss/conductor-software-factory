"""The console's part of local models (docs/model-profiles.md, "Local models"): a profile's tier can be marked as
served by the local server."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from console import app, model_profiles

PAGE = (Path(app.__file__).parent / "console.html").read_text(encoding="utf-8")


def policy(tier):
    return {"version": 1, "defaultProfile": "local", "profiles": {"local": {"roles": {"code": {"tiers": [tier]}}}}}


def test_a_profile_whose_tier_runs_a_local_model_is_saved_and_read_back(tmp_path):
    for agent in ("claude", "codex", "antigravity"):
        saved = model_profiles.save_user_policy(policy({"agent": agent, "model": "gpt-oss:20b", "endpoint": "local"}),
                                                root=tmp_path)
        assert saved["data"]["profiles"]["local"]["roles"]["code"]["tiers"][0]["endpoint"] == "local"
    assert model_profiles.load_profiles(tmp_path)[0].data["profiles"]["local"]["roles"]["code"]["tiers"][0]["agent"] == "antigravity"


def test_a_tier_served_anywhere_else_is_refused_with_the_field_named(tmp_path):
    with pytest.raises(model_profiles.ProfileError, match="unsupported endpoint"):
        model_profiles.save_user_policy(policy({"agent": "claude", "model": "m", "endpoint": "moon"}), root=tmp_path)
    with pytest.raises(model_profiles.ProfileError, match="names its model"):
        model_profiles.save_user_policy(policy({"agent": "claude", "endpoint": "local"}), root=tmp_path)


def test_a_local_tiers_host_is_saved_and_read_back_and_one_that_is_no_address_is_refused(tmp_path):
    saved = model_profiles.save_user_policy(policy({"agent": "claude", "model": "qwen3.8:27b", "endpoint": "local",
                                                    "host": "model-box"}), root=tmp_path)
    assert saved["data"]["profiles"]["local"]["roles"]["code"]["tiers"][0]["host"] == "model-box"
    assert model_profiles.load_profiles(tmp_path)[0].data["profiles"]["local"]["roles"]["code"]["tiers"][0]["host"] == "model-box"
    with pytest.raises(model_profiles.ProfileError, match="not a local model server's address"):
        model_profiles.save_user_policy(policy({"agent": "claude", "model": "m", "endpoint": "local",
                                                "host": "model-box and another-host"}), root=tmp_path)
    with pytest.raises(model_profiles.ProfileError, match='only a tier with "endpoint": "local"'):
        model_profiles.save_user_policy(policy({"agent": "claude", "model": "claude-sonnet-5", "host": "model-box"}),
                                        root=tmp_path)


def test_a_tier_served_locally_has_a_named_line_for_its_servers_host_that_reads_localhost_when_empty():
    """The field first sat under the Served by choice, 125px wide and with no name: the person asked for it to be
    fixed (2026-12-12). It is a line of its own under the tier, from the Model field to the Served by choice."""
    line = re.search(r'\$\{hosted\?`<div class="host-row">.*?</div></div>`:""\}', PAGE).group(0)
    assert line.startswith('${hosted?`<div class="host-row"><span>Server host</span><div class="host-field"><input')
    assert 'placeholder="localhost"' in line and 'value="${esc(tier.host||"")}"' in line
    assert 'onchange="setHost(${at},this.value.trim())"' in line
    assert "Empty runs the model on this machine" in line          # said under the field while it is empty
    # Between the Served by choice and Remove in the page, so a narrow screen reads them in that order.
    row = re.search(r'<div class="served\$\{hosted\}">.*?<div class="x\$\{hosted\}">', PAGE, re.S).group(0)
    assert 'class="host-row"' in row
    assert re.search(r"^\.roles>\.host-row\{grid-column:2/-1;display:grid;grid-template-columns:subgrid", PAGE, re.M)
    assert re.search(r"^\.roles>\.host-row>\.host-field\{grid-column:2/4;", PAGE, re.M)
    # An empty field removes the host (this machine), and a tier handed back to its provider keeps none.
    assert re.search(r"function setHost\(p, r, t, v\)\{.*if\(v\) tier\.host = v; else delete tier\.host", PAGE)
    assert re.search(r"function setServed\(p, r, t, v\)\{.*else \{ delete tier\.endpoint; delete tier\.host; \}", PAGE)


def test_a_new_profile_is_made_on_the_page_as_a_copy_of_one_that_exists():
    form = re.search(r'<form class="card-body newprof" onsubmit="addProfile\(\); return false">.*?</form>', PAGE, re.S).group(0)
    assert 'id="newProfName"' in form and 'id="newProfFrom"' in form and 'type="submit">Add profile<' in form
    made = re.search(r"function addProfile\(\)\{.*?\n\}", PAGE, re.S).group(0)
    assert "d.profiles[name] = clone(d.profiles[from] || {roles:{}})" in made
    # A name the page cannot carry in its own handlers, an empty one and one already taken are refused in words.
    assert r"/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(name)" in made and "DRAFT.profiles[name]" in made
    assert "Give the profile a name." in made and "already exists" in made
    assert '<section class="prof" id="prof_${esc(name)}">' in PAGE       # where the page scrolls to once it is made


def test_each_tier_of_a_profile_has_a_control_for_where_its_model_is_served():
    assert "setServed(${at},this.value)" in PAGE and 'option value="local"' in PAGE
    # Choosing the provider removes the field: a cloud tier is saved as every profile had it, with no endpoint.
    assert re.search(r"function setServed\(p, r, t, v\)\{.*if\(v\) tier\.endpoint = v; else \{ delete tier\.endpoint", PAGE)
    header = re.search(r'<div class="roles">(.*?)\$\{rows\.join', PAGE).group(1)
    grid = re.search(r"^\.roles\{display:grid;grid-template-columns:([^;]+);", PAGE, re.M).group(1)
    assert header.count('class="h"') == 5 and len(re.findall(r"minmax\([^)]*\)|(?<![\w(,])1fr|auto", grid)) == 5


def test_a_local_tier_has_an_effort_choice_that_is_medium_until_someone_raises_it():
    """The person's rule (2026-12-17): a local session runs at medium unless its tier names more. Build c1ca60e1's
    plan session, sent no effort, thought for nine minutes at the model's own xhigh before its first step."""
    line = re.search(r'<div class="host-row"><span>Effort</span>.*?</select>', PAGE).group(0)
    assert '<option value="" ${tier.effort?"":"selected"}>Medium (default)</option>' in line
    assert 'onchange="setEffort(${at},this.value)"' in line
    assert "function setEffort(p, r, t, v){ edited(d => { const tier = roleAt(d,p,r,t); if(v) tier.effort = v; else delete tier.effort; }); }" in PAGE
