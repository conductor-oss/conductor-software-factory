from __future__ import annotations

from console.model_profiles import bootstrap_profiles, load_profiles


def test_bootstrap_creates_editable_anthropic_profile(tmp_path):
    starter = bootstrap_profiles(tmp_path)
    assert starter.name == "models.json"
    profiles = load_profiles(tmp_path)
    assert profiles[0].data["defaultProfile"] == "anthropic-standard"
    assert profiles[0].data["profiles"]["openai-standard"]["roles"]["code"]["tiers"][0]["model"] == "gpt-5.6-terra"
    assert bootstrap_profiles(tmp_path) == starter  # never overwrites a user's file
    assert [profile.path.name for profile in profiles] == ["models.json"]


def test_the_starter_file_has_a_google_profile_on_antigravity(tmp_path):
    bootstrap_profiles(tmp_path)
    google = load_profiles(tmp_path)[0].data["profiles"]["google-standard"]
    tiers = [t for cfg in google["roles"].values() for t in (cfg.get("tiers") or [cfg])]
    assert tiers and all(t["agent"] == "antigravity" and t["model"].startswith("gemini-") for t in tiers)
    prices = load_profiles(tmp_path)[0].data.get("prices") or {}
    assert all(t["model"] in prices for t in tiers), "every Antigravity model the profile names has a price"
