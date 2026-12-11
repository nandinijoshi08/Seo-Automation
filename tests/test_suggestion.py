import sys, pathlib, json
import pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from analyzer import analyze_page
import suggestions
from suggestions import SuggestionEngine, needs_suggestion

BAD = "<html><head><title>Home</title></head><body><h1>Handmade Leather Wallets</h1><p>" + "durable stitched leather " * 60 + "</p></body></html>"

class FakeResp:
    def __init__(self, text): self.text = text
class FakeModels:
    def __init__(self, replies): self.replies, self.calls = list(replies), 0
    def generate_content(self, **kw):
        self.calls += 1
        return FakeResp(self.replies.pop(0))
class FakeClient:
    def __init__(self, replies): self.models = FakeModels(replies)

def page(): return analyze_page("https://shop.com/wallets", BAD, 200)

def test_needs_suggestion():
    assert needs_suggestion(page())
    assert not needs_suggestion(analyze_page("https://x.com/", "", 404))

@pytest.fixture
def no_env(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

def test_no_key_means_mock(no_env):
    eng = SuggestionEngine()
    s = eng.suggest(page())
    assert eng.mock and s.source == "mock" and s.within_limits

def test_key_from_environment_means_real_mode(no_env, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "abc123")
    monkeypatch.setenv("GEMINI_MODEL", "my-model")
    eng = SuggestionEngine()
    assert not eng.mock and eng.api_key == "abc123" and eng.model == "my-model"

def test_empty_key_means_mock(no_env, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert SuggestionEngine().mock

def test_gemini_valid_json_used():
    good = json.dumps({"title": "Handmade Leather Wallets | Shop Durable Designs", "meta_description": "Browse handmade leather wallets with durable stitching and classic designs. Find your perfect wallet today."})
    eng = SuggestionEngine(api_key="real", client=FakeClient(["```json\n" + good + "\n```"]))
    s = eng.suggest(page())
    assert s.source == "gemini" and s.within_limits and s.suggested_title.startswith("Handmade")

def test_retry_on_bad_lengths():
    bad = json.dumps({"title": "Wallets", "meta_description": "Wallets."})
    good = json.dumps({"title": "Handmade Leather Wallets | Shop Durable Designs", "meta_description": "Browse handmade leather wallets with durable stitching and classic designs. Find your perfect wallet today."})
    client = FakeClient([bad, good])
    s = SuggestionEngine(api_key="real", client=client).suggest(page())
    assert client.models.calls == 2 and s.within_limits

def test_api_error_is_captured_not_raised():
    s = SuggestionEngine(api_key="real", client=FakeClient(["not json"])).suggest(page())
    assert s.error and not s.within_limits