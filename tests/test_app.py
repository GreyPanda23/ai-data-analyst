"""The app, driven by Streamlit's AppTest with a fake AI: no internet, no key."""

import threading

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import config
from analyst import llm

PRIVATE = b"customer_id,city,spend\n" + b"\n".join(f"C{i},{'Dubai' if i % 2 else 'Doha'},{100 + i}".encode() for i in range(40))


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch):
    sent = []

    def chat(system, user):
        sent.append(user)
        if "DuckDB" in system:
            return "SELECT count(*) AS n FROM data"
        if "pandas code" in system:
            return "result = len(df)"
        return '{"summary": []}' if "management report" in system else "See above."
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(llm, "ollama_available", lambda: False)
    st.cache_data.clear()
    return sent


def start() -> AppTest:
    at = AppTest.from_file(str(config.BASE_DIR / "app.py"), default_timeout=60).run()
    assert not at.exception
    return at


def click(at, label):
    button = next(b for b in at.button if b.label == label)
    assert not button.disabled, f"{label} is disabled"
    at = button.click().run()
    assert not at.exception
    return at


def upload(at, data=PRIVATE, name="private.csv"):
    at = at.file_uploader[0].set_value((name, data, "text/csv")).run()
    assert not at.exception
    return at


def ask(at, question="How many?"):
    at.text_input[0].set_value(question)
    return click(at, "Ask")


def test_start_page():
    at = start()
    assert "Turn a spreadsheet into answers" in at.header[0].value and not at.tabs


def test_sample_data_through_every_tab(fake_ai):
    at = click(start(), "Sales orders (messy on purpose)")
    assert [m.value for m in at.metric][:2] == ["1,215", "72.6%"]
    assert any("Oman went from" in m.value.replace("\\", "") for m in at.markdown)
    at = ask(at)
    assert any(m.value == "See above\\." for m in at.markdown) and len(fake_ai) == 2
    at = click(at, "Write it in Python too")
    assert any("result = len(df)" in c.value for c in at.code)
    at = click(at, "Create the report")
    assert at.session_state.word["bytes"][:2] == b"PK" and len(fake_ai) == 4


def test_private_file_is_not_sent_without_permission(fake_ai):
    at = upload(start())
    assert at.metric[0].value == "40"
    assert next(b for b in at.button if b.label == "Ask").disabled and at.text_input[0].disabled
    at = click(at, "Create the report")                # works, without AI
    assert at.session_state.word["story"].model is None
    assert fake_ai == []


def test_permission_allows_sending_and_ends_with_the_file(fake_ai):
    at = upload(start())
    at = ask(at.toggle[0].set_value(True).run())
    assert len(fake_ai) == 2
    at = upload(at, PRIVATE + b"\nC99,Doha,7", "other.csv")
    assert at.toggle[0].value is False and next(b for b in at.button if b.label == "Ask").disabled
    assert at.session_state.answers == []


def test_sheets_can_be_switched():
    at = click(start(), "Sales targets (report-style)")
    assert at.metric[0].label == "Line items"
    sheet = next(s for s in at.selectbox if s.label == "Sheet")
    at = sheet.set_value("Notes").run()
    assert not at.exception and "No table found" in at.warning[0].value


def test_the_cleaned_download_can_be_opened_again():
    at = click(start(), "Sales orders (messy on purpose)")
    at = upload(at, at.session_state.file["cleaned"].df.to_csv(index_label="file_row").encode("utf-8-sig"), "cleaned.csv")
    assert at.metric[0].value == "1,203" and not at.error


def test_bad_file_shows_a_message():
    at = upload(start(), b"", "empty.csv")
    assert "empty" in at.error[0].value


def test_ai_problems_are_shown_not_raised(monkeypatch):
    at = click(start(), "Sales orders (messy on purpose)")
    monkeypatch.setattr(llm, "chat", lambda *a: (_ for _ in ()).throw(llm.LLMUnavailable("Free-model limit reached")))
    at = ask(at)
    assert "limit reached" in at.error[0].value


def test_text_from_the_data_cannot_add_links_or_pictures():
    rows = "\n".join(f"P{i},![x](http://evil.example/{i % 2}),{10 + i}" for i in range(60))
    at = upload(start(), f"item_id,kind,amount\n{rows}".encode(), "x.csv")
    assert not any("![x](http" in m.value for m in at.markdown)


def test_model_choice_is_separate_for_each_visitor():
    local = next(label for label in config.MODEL_CHOICES if "local" in label)
    other = threading.Thread(target=lambda: llm.use(local))
    other.start()
    other.join()
    assert llm.active().label == config.DEFAULT_MODEL


@pytest.mark.parametrize("keys, shown", [
    ({"OPENROUTER_API_KEY"}, {"openrouter"}),
    ({"OPENROUTER_API_KEY", "GROQ_API_KEY"}, {"openrouter", "groq"}),
    ({"GROQ_API_KEY"}, {"groq"}),
    (set(), {"openrouter", "groq"}),           # no key at all: all stay, so choosing one explains how to add one
])
def test_cloud_models_appear_only_with_their_key(monkeypatch, keys, shown):
    for provider in config.PROVIDERS.values():
        if provider["key"] in keys:
            monkeypatch.setenv(provider["key"], "test-key")
        else:
            monkeypatch.delenv(provider["key"], raising=False)
    at = start()
    backends = {config.MODEL_CHOICES[label][0] for label in at.selectbox(key="model").options}
    assert backends == shown


def test_the_companion_app_is_linked():
    at = start()
    assert any(config.KNOWLEDGE_ASSISTANT_URL in c.value for c in at.sidebar.caption)


def test_fill_choices_and_excel_download():
    at = click(start(), "Sales orders (messy on purpose)")
    downloads = [b.proto.label for b in at.get("download_button")]
    assert "Download the cleaned data (Excel, changes highlighted)" in downloads and "Download as CSV" in downloads
    at.selectbox(key=next(s.key for s in at.selectbox if s.key and s.key.endswith("_rating"))).select("median").run()
    assert not at.exception
    assert any("Filled with the median: 4" in c.value.replace("\\", "") for c in at.caption)
    assert any(b.proto.label.startswith("Download as CSV (without filling") for b in at.get("download_button"))


def test_a_python_file_opens_and_its_tables_can_be_chosen():
    rows = ",\n".join(f'    {{"item": "I{i}", "kind": "{"ab"[i % 2]}", "amount": {10 + i}}}' for i in range(40))
    code = f"items = [\n{rows},\n]\nprices = {{'kind': ['a', 'b', 'c'], 'price': [1, 2, 3]}}\n".encode()
    at = upload(start(), code, "data.py")
    assert not at.error and at.selectbox(key=next(s.key for s in at.selectbox if s.label == "Table")).value == "items"
    assert any("without running it" in c.value for c in at.caption)
