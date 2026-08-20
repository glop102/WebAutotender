import re
from pathlib import Path

import pytest

from builtin_addons.html import (
    _command_args_for_template,
    _command_docstrings_for_template,
    _node_key,
    _proc_id_filter,
    _toast_oob,
    _var_type_names,
    _vars_entry_delete,
    _vars_type,
    _vars_value,
    templates,
)
from pipeline_backend.commands import Commands
from pipeline_backend.variables import (
    Dictionary,
    Integer,
    String,
    StringList,
    VariableList,
)
from pipeline_backend.workflows import ProcessingStep


def test_toast_oob_escapes_message_html():
    toast = _toast_oob("Procedure '<script>alert(1)</script>' already exists.")

    assert "<script>" not in toast
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in toast


def test_toast_oob_targets_persistent_toast_container():
    toast = _toast_oob("message")

    assert 'hx-swap-oob="innerHTML:#toast"' in toast
    assert "innerHTML = ''" in toast


def test_base_template_has_toast_container_and_error_handler():
    template = Path("builtin_addons/html/templates/base.html").read_text()

    assert '<div id="toast"></div>' in template
    assert "htmx:responseError" in template
    assert "span.textContent = message" in template


# ---------------------------------------------------------------------------
# Variable paths: a Dictionary key that looks like a number is still a dict key.
# List indices arrive from JSON as ints, so the container has to decide how a
# path element is read - never the shape of the key.
# ---------------------------------------------------------------------------

def _numeric_key_dict():
    return {"cfg": Dictionary({"2024": String("old"), "name": String("n")})}


def test_vars_value_writes_to_numeric_looking_dictionary_key():
    vars_dict = _numeric_key_dict()

    _vars_value(vars_dict, "cfg", ["2024"], "new")

    assert vars_dict["cfg"].value["2024"].value == "new"


def test_vars_value_writes_to_negative_looking_dictionary_key():
    vars_dict = {"cfg": Dictionary({"-7": String("old")})}

    _vars_value(vars_dict, "cfg", ["-7"], "new")

    assert vars_dict["cfg"].value["-7"].value == "new"


def test_vars_type_changes_type_of_numeric_looking_dictionary_key():
    vars_dict = _numeric_key_dict()

    assert _vars_type(vars_dict, "cfg", ["2024"], "Integer") is True
    assert isinstance(vars_dict["cfg"].value["2024"], Integer)


def test_vars_entry_delete_removes_numeric_looking_dictionary_key():
    vars_dict = _numeric_key_dict()

    _vars_entry_delete(vars_dict, "cfg", [], None, "2024")

    assert "2024" not in vars_dict["cfg"].value
    assert "name" in vars_dict["cfg"].value


def test_vars_value_walks_a_numeric_dictionary_key_into_a_list():
    vars_dict = {"v": Dictionary({"99": VariableList([String("a"), String("b")])})}

    _vars_value(vars_dict, "v", ["99", 1], "B")

    assert [entry.value for entry in vars_dict["v"].value["99"].value] == ["a", "B"]


def test_vars_value_still_indexes_lists_by_position():
    vars_dict = {"s": StringList(["x", "y"])}

    _vars_value(vars_dict, "s", [1], "Y")

    assert vars_dict["s"].value == ["x", "Y"]


def test_node_key_dispatches_on_the_container_not_the_key_shape():
    numeric_keyed = Dictionary({"2024": String("v")})
    a_list = StringList(["a", "b"])

    assert _node_key(numeric_keyed, "2024") == "2024"
    assert _node_key(a_list, 1) == 1
    assert _node_key(a_list, "1") == 1


# ---------------------------------------------------------------------------
# Step element ids double as htmx targets, so they have to stay valid CSS
# selectors no matter what the user called the procedure.
# ---------------------------------------------------------------------------

AWKWARD_PROC_NAMES = [
    "my proc",
    'has "quotes"',
    "has 'apostrophes'",
    "1leading_digit",
    "a.b#c",
    "x');alert(1)//",
]


def _render_step_row(proc_name: str) -> str:
    command_args = _command_args_for_template()
    command_with_args = next(name for name, args in command_args.items() if args)
    return templates.get_template("partials/step_row.html").render(
        step=ProcessingStep(command_with_args),
        step_idx=0,
        workflow_uuid="wf-uuid",
        proc_name=proc_name,
        command_groups=Commands.get_commands_grouped(),
        command_args=command_args,
        command_docs=_command_docstrings_for_template(),
        var_types=_var_type_names(),
    )


@pytest.mark.parametrize("proc_name", AWKWARD_PROC_NAMES)
def test_step_row_id_is_a_valid_css_selector(proc_name):
    rendered = _render_step_row(proc_name)

    ids = re.findall(r'id="(step-[^"]*)"', rendered)
    assert ids, "step row rendered no step id"
    for element_id in ids:
        assert re.fullmatch(r"step-[0-9a-f]{12}-\d+", element_id)


@pytest.mark.parametrize("proc_name", AWKWARD_PROC_NAMES)
def test_arg_rows_target_the_id_the_step_row_emits(proc_name):
    rendered = _render_step_row(proc_name)

    step_id = re.search(r'id="(step-[^"]*)"', rendered).group(1)
    targets = set(re.findall(r'hx-target="#(step-[^"]*)"', rendered))
    assert targets, "no argument row targeted the step"
    assert targets == {step_id}


def test_proc_id_is_stable_and_distinguishes_procedures():
    assert _proc_id_filter("start") == _proc_id_filter("start")
    assert _proc_id_filter("start") != _proc_id_filter("finish")
