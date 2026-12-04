"""Starter test file for Person 2 (backend/extractor/)."""

from backend.extractor.ydl_options import build_ydl_opts


def test_build_ydl_opts_defaults_and_v2_cookies_hook() -> None:
    opts = build_ydl_opts(extract_flat='in_playlist')
    assert opts['extract_flat'] == 'in_playlist'
    assert 'cookiesfrombrowser' not in opts

    cookie_opts = build_ydl_opts(cookies_from_browser='chrome')
    assert cookie_opts['cookiesfrombrowser'] == ('chrome',)
