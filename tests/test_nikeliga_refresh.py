import json

from scrapers.nikeliga import batch


def test_refresh_keeps_referee_when_page_has_none(tmp_path, monkeypatch):
    (tmp_path / "json").mkdir()
    (tmp_path / "html").mkdir()
    (tmp_path / "matches_index.json").write_text(json.dumps([{"id": 1, "url": "u"}]), encoding="utf-8")
    path = tmp_path / "json" / "1.json"
    path.write_text(json.dumps({"season": 2026, "meta": {"referee": "Ruc"}}), encoding="utf-8")
    monkeypatch.setattr(batch, "fetch_html", lambda url: "")
    monkeypatch.setattr(batch, "RATE_LIMIT_SLEEP", 0)

    for parsed, expected in (("", "Ruc"), ("Chromý", "Chromý")):
        monkeypatch.setattr(batch, "parse_match", lambda html, url, ref=parsed: {"meta": {"referee": ref}})
        assert batch.refresh_upcoming(tmp_path) == (1, 0)
        assert json.loads(path.read_text(encoding="utf-8"))["meta"]["referee"] == expected
