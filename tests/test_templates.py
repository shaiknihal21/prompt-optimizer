"""Unit tests for the prompt-template module."""

from __future__ import annotations

import pytest

from optimizer import templates as tmpl_mod
from optimizer.templates import Template


@pytest.fixture
def isolated_templates(tmp_path, monkeypatch):
    """Redirect template storage to a per-test temp dir."""
    monkeypatch.setattr(tmpl_mod, "TEMPLATES_DIR", tmp_path)
    monkeypatch.setattr(tmpl_mod, "TEMPLATES_PATH", tmp_path / "templates.json")
    yield tmp_path


def test_variables_extracts_in_order():
    t = Template(
        name="x",
        body="Write {{tone}} email to {{recipient}} about {{topic}}.",
    )
    assert t.variables() == ["tone", "recipient", "topic"]


def test_variables_dedupes():
    t = Template(name="x", body="{{a}} and {{a}} and {{b}}")
    assert t.variables() == ["a", "b"]


def test_variables_handles_whitespace():
    t = Template(name="x", body="{{ tone }} or {{recipient}}")
    assert t.variables() == ["tone", "recipient"]


def test_variables_empty():
    assert Template(name="x", body="No vars here.").variables() == []


def test_render_substitutes_known_vars():
    t = Template(name="x", body="Hello {{name}}!")
    assert t.render({"name": "Sarah"}) == "Hello Sarah!"


def test_render_keeps_missing_vars_as_placeholders():
    t = Template(name="x", body="Hello {{name}} from {{place}}!")
    assert t.render({"name": "Sarah"}) == "Hello Sarah from {{place}}!"


def test_render_empty_value_keeps_placeholder():
    t = Template(name="x", body="Hello {{name}}!")
    assert t.render({"name": ""}) == "Hello {{name}}!"


def test_save_and_load_round_trip(isolated_templates):
    tmpl_mod.save_template("greeting", "Hi {{name}}, welcome.")
    loaded = tmpl_mod.get_templates()
    assert len(loaded) == 1
    assert loaded[0].name == "greeting"
    assert loaded[0].body == "Hi {{name}}, welcome."


def test_save_updates_existing_template(isolated_templates):
    tmpl_mod.save_template("x", "v1")
    tmpl_mod.save_template("x", "v2")
    loaded = tmpl_mod.get_templates()
    assert len(loaded) == 1
    assert loaded[0].body == "v2"


def test_delete_template(isolated_templates):
    tmpl_mod.save_template("a", "body a")
    tmpl_mod.save_template("b", "body b")
    tmpl_mod.delete_template("a")
    assert [t.name for t in tmpl_mod.get_templates()] == ["b"]


def test_get_template_by_name(isolated_templates):
    tmpl_mod.save_template("foo", "bar")
    found = tmpl_mod.get_template("foo")
    assert found is not None
    assert found.body == "bar"
    assert tmpl_mod.get_template("missing") is None


def test_corrupt_file_returns_empty(isolated_templates):
    isolated_templates.joinpath("templates.json").write_text(
        "{ broken json", encoding="utf-8"
    )
    assert tmpl_mod.get_templates() == []


def test_save_rejects_empty_name(isolated_templates):
    with pytest.raises(ValueError):
        tmpl_mod.save_template("", "body")
    with pytest.raises(ValueError):
        tmpl_mod.save_template("   ", "body")


def test_save_rejects_empty_body(isolated_templates):
    with pytest.raises(ValueError):
        tmpl_mod.save_template("name", "")
    with pytest.raises(ValueError):
        tmpl_mod.save_template("name", "   ")


def test_save_rejects_oversized_name(isolated_templates):
    with pytest.raises(ValueError):
        tmpl_mod.save_template("x" * (tmpl_mod.MAX_NAME_LEN + 1), "body")


def test_save_respects_limit(isolated_templates, monkeypatch):
    monkeypatch.setattr(tmpl_mod, "MAX_TEMPLATES", 3)
    tmpl_mod.save_template("a", "1")
    tmpl_mod.save_template("b", "2")
    tmpl_mod.save_template("c", "3")
    with pytest.raises(ValueError):
        tmpl_mod.save_template("d", "4")
