import json
import re
from html import unescape
from pathlib import Path

import pytest

from builtin_addons.html import (
    UISignalsQueue,
    _command_args_for_template,
    _get_or_create_workflow_draft,
    _instance_rev,
    _command_docstrings_for_template,
    _node_key,
    _proc_id_filter,
    _toast_oob,
    _var_type_names,
    _vars_entry_delete,
    _vars_type,
    _vars_value,
    delete_workflow,
    discard_design,
    get_instance_row,
    save_workflow,
    spawn_instance,
    workflow_drafts,
    templates,
    toggle_workflow_pause,
)
from pipeline_backend.commands import Commands
from pipeline_backend.event_callbacks import EventCallbacksManager
from pipeline_backend.manager import pipelineManager
from pipeline_backend.variables import (
    Boolean,
    Dictionary,
    Integer,
    String,
    StringList,
    VariableList,
    WorkVariable,
)
from pipeline_backend.workflows import ProcessingStep, Workflow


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


# ---------------------------------------------------------------------------
# Spawning must refuse an override it cannot represent, rather than storing a
# half-converted variable the first command would then misread.
# ---------------------------------------------------------------------------

class _FakeRequest:
    """Enough of a Request for the spawn handler - it only awaits .form()."""

    def __init__(self, form: dict):
        self._form = form

    async def form(self):
        return self._form


@pytest.fixture
def spawn_workflow(monkeypatch):
    """A workflow registered in the global context the html addon reads from."""
    workflow = Workflow(pipelineManager.ctx)
    workflow.name = "spawn test"
    pipelineManager.ctx.workflows[workflow.uuid] = workflow

    # Keep the handler from touching the on-disk state file
    monkeypatch.setattr(pipelineManager, "save_state", lambda *a, **kw: None)

    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr(pipelineManager, "notify_of_something_happening", _noop)

    yield workflow

    for instance in workflow.get_instances():
        pipelineManager.ctx.instances.pop(instance.uuid, None)
    pipelineManager.ctx.workflows.pop(workflow.uuid, None)


async def _spawn(workflow, var_name, argtype, raw_value):
    request = _FakeRequest(
        {f"arg__{var_name}": raw_value, f"argtype__{var_name}": argtype}
    )
    return await spawn_instance(request, workflow.uuid)


@pytest.mark.parametrize(
    "typename, raw_value",
    [
        ("StringList", "['a', 'b']"),
        ("VariableNameList", "['a']"),
        ("Dictionary", "{'k': 'v'}"),
        ("Integer", "not a number"),
    ],
)
async def test_spawn_rejects_an_override_it_cannot_parse(spawn_workflow, typename, raw_value):
    spawn_workflow.setup_variables["arg"] = WorkVariable.class_from_name(typename)()

    response = await _spawn(spawn_workflow, "arg", typename, raw_value)
    body = response.body.decode()

    assert spawn_workflow.get_instances() == []
    assert "Cannot spawn" in body
    assert typename in body
    # the modal must stay open so the value can be corrected
    assert 'hx-swap-oob="delete"' not in body


async def test_spawn_accepts_a_valid_scalar_override(spawn_workflow):
    spawn_workflow.setup_variables["arg"] = String("default")

    response = await _spawn(spawn_workflow, "arg", "String", "chosen")

    spawned = spawn_workflow.get_instances()
    assert len(spawned) == 1
    assert spawned[0].variables["arg"].value == "chosen"
    assert 'hx-swap-oob="delete"' in response.body.decode()


async def test_spawn_accepts_the_booleans_the_dialog_offers(spawn_workflow):
    spawn_workflow.setup_variables["flag"] = Boolean(False)

    await _spawn(spawn_workflow, "flag", "Boolean", "true")

    spawned = spawn_workflow.get_instances()
    assert len(spawned) == 1
    assert spawned[0].variables["flag"].value is True


# ---------------------------------------------------------------------------
# Design drafts exist only while there are unsaved edits
# ---------------------------------------------------------------------------

async def test_saving_a_design_drops_the_draft(spawn_workflow):
    draft = _get_or_create_workflow_draft(spawn_workflow.uuid)
    draft.name = "edited"
    assert spawn_workflow.uuid in workflow_drafts

    await save_workflow(_FakeRequest({"name": "edited", "user_notes": ""}), spawn_workflow.uuid)

    assert spawn_workflow.uuid not in workflow_drafts
    assert pipelineManager.ctx.workflows[spawn_workflow.uuid].name == "edited"


async def test_saved_workflow_is_wired_to_the_live_context(spawn_workflow):
    _get_or_create_workflow_draft(spawn_workflow.uuid)

    await save_workflow(_FakeRequest({"name": "edited", "user_notes": ""}), spawn_workflow.uuid)

    assert pipelineManager.ctx.workflows[spawn_workflow.uuid].ctx is pipelineManager.ctx


def test_discarding_a_design_drops_the_draft(spawn_workflow):
    draft = _get_or_create_workflow_draft(spawn_workflow.uuid)
    draft.name = "edited"

    discard_design(None, spawn_workflow.uuid)

    assert spawn_workflow.uuid not in workflow_drafts
    assert pipelineManager.ctx.workflows[spawn_workflow.uuid].name == "spawn test"


def test_a_draft_does_not_pin_a_copy_of_the_whole_context(spawn_workflow):
    other = Workflow(pipelineManager.ctx)
    other.uuid = "other-wf"
    pipelineManager.ctx.workflows["other-wf"] = other
    try:
        draft = _get_or_create_workflow_draft(spawn_workflow.uuid)

        assert draft.ctx is pipelineManager.ctx
        assert draft.ctx.workflows["other-wf"] is other
    finally:
        pipelineManager.ctx.workflows.pop("other-wf", None)


# ---------------------------------------------------------------------------
# Deleting a workflow must take its instances with it
# ---------------------------------------------------------------------------

async def test_deleting_a_workflow_deletes_its_instances(spawn_workflow):
    spawned = [spawn_workflow.spawn_instance() for _ in range(3)]
    assert all(inst.uuid in pipelineManager.ctx.instances for inst in spawned)

    await delete_workflow(spawn_workflow.uuid)

    assert spawn_workflow.uuid not in pipelineManager.ctx.workflows
    for inst in spawned:
        assert inst.uuid not in pipelineManager.ctx.instances


async def test_deleting_a_workflow_leaves_other_workflows_instances_alone(spawn_workflow):
    keeper = Workflow(pipelineManager.ctx)
    keeper.uuid = "keeper-wf"
    pipelineManager.ctx.workflows["keeper-wf"] = keeper
    try:
        doomed = spawn_workflow.spawn_instance()
        survivor = keeper.spawn_instance()

        await delete_workflow(spawn_workflow.uuid)

        assert doomed.uuid not in pipelineManager.ctx.instances
        assert pipelineManager.ctx.instances[survivor.uuid] is survivor
    finally:
        pipelineManager.ctx.instances.pop("keeper-wf", None)
        for inst in keeper.get_instances():
            pipelineManager.ctx.instances.pop(inst.uuid, None)
        pipelineManager.ctx.workflows.pop("keeper-wf", None)


async def test_no_instance_outlives_its_workflow_in_the_saved_state(spawn_workflow):
    spawn_workflow.spawn_instance()

    await delete_workflow(spawn_workflow.uuid)

    workflow_uuids = set(pipelineManager.ctx.workflows)
    orphans = [
        inst.uuid
        for inst in pipelineManager.ctx.instances.values()
        if inst.workflow_uuid not in workflow_uuids
    ]
    assert orphans == []


# ---------------------------------------------------------------------------
# Instance row refreshing. A page left open is refreshed for as long as it stays
# open, so anything wasteful here is paid continuously - see the comments on
# instance_row.html and the RefreshInstance handler in base.html.
# ---------------------------------------------------------------------------

def _row_html(workflow, instance) -> str:
    return get_instance_row(None, workflow.uuid, instance.uuid).body.decode()


def test_instance_row_only_polls_while_expanded(spawn_workflow):
    instance = spawn_workflow.spawn_instance({})

    trigger = re.search(r'hx-trigger="([^"]*)"', _row_html(spawn_workflow, instance)).group(1)

    # A bare "open" is looked up on window by htmx, where it is a function and so
    # always true - which had every running row polling, expanded or not.
    assert "this.open" in trigger
    assert not re.search(r"(?<![.\w])open\b", trigger)
    assert "!document.hidden" in trigger


def test_instance_row_is_not_resent_when_nothing_changed(spawn_workflow):
    instance = spawn_workflow.spawn_instance({})
    rev = _instance_rev(instance)
    assert f'"rev": "{rev}"' in unescape(_row_html(spawn_workflow, instance))

    response = get_instance_row(None, spawn_workflow.uuid, instance.uuid, rev=rev)

    assert response.status_code == 204
    assert response.body == b""


@pytest.mark.parametrize(
    "change",
    [
        lambda inst: inst.log_line("something happened"),
        lambda inst: inst.variables.__setitem__("v", String("x")),
        lambda inst: setattr(inst, "processing_step", ("start", 3)),
    ],
)
def test_instance_row_is_resent_once_it_changes(spawn_workflow, change):
    instance = spawn_workflow.spawn_instance({})
    stale_rev = _instance_rev(instance)

    change(instance)
    response = get_instance_row(None, spawn_workflow.uuid, instance.uuid, rev=stale_rev)

    assert response.status_code == 200
    assert f'id="instance-detail-{instance.uuid}"' in response.body.decode()


def test_row_of_a_deleted_instance_is_swapped_out(spawn_workflow):
    response = get_instance_row(None, spawn_workflow.uuid, "no-such-instance", rev="abc")

    assert response.status_code == 200
    assert response.body == b""


async def test_refresh_instance_event_names_the_instance_and_its_workflow(spawn_workflow):
    instance = spawn_workflow.spawn_instance({})
    queue = UISignalsQueue(None)

    await queue.add_new_message(EventCallbacksManager.Events.RefreshInstance, instance.uuid)
    await queue.add_new_message(EventCallbacksManager.Events.RefreshInstance, "already-deleted")

    assert json.loads(queue.message_queue.get_nowait()["data"]) == {
        "instance": instance.uuid,
        "workflow": spawn_workflow.uuid,
    }
    # No workflow to name, but the instance still has to be, so its row can be dropped
    assert json.loads(queue.message_queue.get_nowait()["data"]) == {
        "instance": "already-deleted",
        "workflow": None,
    }


async def test_other_events_still_carry_the_bare_uuid():
    queue = UISignalsQueue(None)

    await queue.add_new_message(EventCallbacksManager.Events.RefreshWorkflows, "some-uuid")

    assert queue.message_queue.get_nowait() == {"event": "RefreshWorkflows", "data": "some-uuid"}


def test_instance_redraws_patch_the_page_in_place(spawn_workflow):
    """A replacing swap collapses an expanded row and resets its log's scroll, so every
    swap that redraws a row or the list has to be a morph."""
    instance = spawn_workflow.spawn_instance({})
    row = _row_html(spawn_workflow, instance)
    listing = templates.get_template("workflow_instances.html").render(
        workflow=spawn_workflow, workflow_uuid=spawn_workflow.uuid, instances=[instance], var_types=[]
    )
    dialog = templates.get_template("partials/spawn_dialog.html").render(
        workflow=spawn_workflow, var_types=[]
    )

    for fragment in (row, listing, dialog):
        swaps = re.findall(r'hx-swap="([^"]*)"', fragment)
        assert swaps
        assert [s for s in swaps if "outerHTML" in s and not s.startswith("morph:")] == []


def test_base_template_loads_the_morph_extension():
    base = (Path(templates.env.loader.searchpath[0]) / "base.html").read_text()

    assert "/ui/static/idiomorph-ext.min.js" in base
    assert 'hx-ext="morph"' in base
    # served from the same folder the script tag points at
    assert (Path(templates.env.loader.searchpath[0]).parent / "static" / "idiomorph-ext.min.js").is_file()


# ---------------------------------------------------------------------------
# Sidebar highlight - rendered by the server from what the page says is selected
# ---------------------------------------------------------------------------

def _active_entries(sidebar_html: str) -> list[str]:
    return re.findall(r'class="sidebar-\w+ active"\s+(?:data-uuid="[^"]*"\s+)?data-sel="([^"]*)"', sidebar_html)


@pytest.mark.parametrize("selected", ["__globals__", "__secrets__"])
def test_sidebar_highlights_the_variable_panes(selected):
    html = templates.get_template("sidebar.html").render(
        workflows=[], selected_uuid=selected, globals_dirty=False, secrets_dirty=False
    )

    assert _active_entries(html) == [selected]


async def test_pausing_a_workflow_keeps_the_sidebar_highlight(spawn_workflow):
    other = Workflow(pipelineManager.ctx)
    pipelineManager.ctx.workflows[other.uuid] = other
    try:
        response = await toggle_workflow_pause(
            _FakeRequest({"selected_uuid": other.uuid}), spawn_workflow.uuid
        )
    finally:
        pipelineManager.ctx.workflows.pop(other.uuid, None)

    assert _active_entries(response.body.decode()) == [other.uuid]


def test_tab_buttons_name_the_morph_extension_themselves(spawn_workflow):
    """A tab's response replaces the tab bar before its content is swapped, so the
    clicked button is out of the page by the time htmx looks up the extension from it
    and cannot inherit hx-ext from <body>."""
    bar = templates.get_template("partials/tab_bar.html").render(
        workflow_uuid=spawn_workflow.uuid, active_tab="instances", dirty=False
    )
    pane = templates.get_template("workflow_pane.html").render(
        workflow=spawn_workflow, workflow_uuid=spawn_workflow.uuid, instances=[],
        var_types=[], active_tab="instances", dirty=False,
    )

    for fragment in (bar, pane):
        buttons = re.findall(r'<button class="tab-btn[^>]*>', fragment)
        assert len(buttons) == 2
        assert all('hx-ext="morph"' in b and 'hx-swap="morph:innerHTML"' in b for b in buttons)
