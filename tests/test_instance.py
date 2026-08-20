import re
import pytest
from datetime import datetime
from pipeline_backend.instances import CONSOLE_LOG_MAX_LINES, Instance
from pipeline_backend.workflows import Workflow
from pipeline_backend.variables import String, Integer, Float, VariablePath, StringList, VariableList, VariableNameList, Dictionary
from pipeline_backend.manager import PipelineManager


@pytest.fixture
def workflow(mgr):
    wf = Workflow(mgr.ctx)
    wf.uuid = "wf-instance-test"
    wf.name = "Instance Test"
    mgr.ctx.workflows[wf.uuid] = wf
    return wf


class TestVariableLookupChain:
    def test_instance_variable_found(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("instance_val")
        assert inst["x"].value == "instance_val"

    def test_instance_variable_shadows_constant(self, workflow):
        workflow.constants["x"] = String("constant_val")
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("instance_val")
        assert inst["x"].value == "instance_val"

    def test_falls_through_to_constant(self, workflow):
        workflow.constants["x"] = String("constant_val")
        inst = workflow.spawn_instance()
        assert inst["x"].value == "constant_val"

    def test_constant_shadows_setup_variable(self, workflow):
        workflow.constants["x"] = String("constant_val")
        inst = workflow.spawn_instance()
        workflow.setup_variables["x"] = String("setup_val")
        assert inst["x"].value == "constant_val"

    def test_falls_through_to_setup_variable_added_after_spawn(self, workflow):
        inst = workflow.spawn_instance()
        workflow.setup_variables["late_var"] = String("setup_val")
        assert inst["late_var"].value == "setup_val"

    def test_setup_variables_copied_to_instance_at_spawn(self, workflow):
        workflow.setup_variables["x"] = String("default")
        inst = workflow.spawn_instance()
        assert "x" in inst.variables
        assert inst["x"].value == "default"

    def test_spawn_override_replaces_setup_default(self, workflow):
        workflow.setup_variables["x"] = String("default")
        inst = workflow.spawn_instance({"x": String("override")})
        assert inst["x"].value == "override"

    def test_falls_through_to_global_variable(self, mgr, workflow):
        mgr.ctx.variables["g"] = Integer(42)
        inst = workflow.spawn_instance()
        assert inst["g"].value == 42

    def test_falls_through_to_global_secret(self, mgr, workflow):
        mgr.ctx.secrets["s"] = String("secret_val")
        inst = workflow.spawn_instance()
        assert inst["s"].value == "secret_val"

    def test_not_found_raises_keyerror(self, workflow):
        inst = workflow.spawn_instance()
        with pytest.raises(KeyError):
            _ = inst["nonexistent"]

    def test_lookup_returns_copy_not_reference(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("original")
        got = inst["x"]
        got.value = "mutated"
        assert inst["x"].value == "original"


class TestContains:
    def test_contains_true_for_instance_var(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["k"] = String("v")
        assert "k" in inst

    def test_contains_true_for_constant(self, workflow):
        workflow.constants["k"] = String("v")
        inst = workflow.spawn_instance()
        assert "k" in inst

    def test_contains_true_for_global(self, mgr, workflow):
        mgr.ctx.variables["g"] = Integer(1)
        inst = workflow.spawn_instance()
        assert "g" in inst

    def test_contains_false_for_missing(self, workflow):
        inst = workflow.spawn_instance()
        assert "missing" not in inst


class TestSetItem:
    def test_stores_value(self, workflow):
        inst = workflow.spawn_instance()
        inst["x"] = String("hello")
        assert inst.variables["x"].value == "hello"

    def test_accepts_variable_name_key(self, workflow):
        inst = workflow.spawn_instance()
        inst[VariablePath("x")] = Integer(5)
        assert inst.variables["x"].value == 5

    def test_stores_copy_not_reference(self, workflow):
        inst = workflow.spawn_instance()
        val = String("original")
        inst["x"] = val
        val.value = "mutated"
        assert inst.variables["x"].value == "original"

    def test_rejects_non_workvar(self, workflow):
        inst = workflow.spawn_instance()
        with pytest.raises(TypeError):
            inst["x"] = "not a workvar"

    def test_overwrites_existing(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("old")
        inst["x"] = String("new")
        assert inst.variables["x"].value == "new"


class TestDelItem:
    def test_deletes_instance_variable(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("val")
        del inst["x"]
        assert "x" not in inst.variables

    def test_delete_missing_raises_keyerror(self, workflow):
        inst = workflow.spawn_instance()
        with pytest.raises(KeyError):
            del inst["nonexistent"]


class TestSpawnInstance:
    def test_registers_in_global_instances(self, mgr, workflow):
        inst = workflow.spawn_instance()
        assert inst.uuid in mgr.ctx.instances

    def test_unregistered_workflow_not_added_to_global(self, mgr):
        wf = Workflow(mgr.ctx)
        wf.uuid = "unregistered"
        wf.name = "Unregistered"
        inst = wf.spawn_instance()
        assert inst.uuid not in mgr.ctx.instances

    def test_sets_workflow_uuid(self, workflow):
        inst = workflow.spawn_instance()
        assert inst.workflow_uuid == workflow.uuid

    def test_initial_processing_step_is_start(self, workflow):
        inst = workflow.spawn_instance()
        assert inst.processing_step == ("start", 0)

    def test_multiple_spawns_have_unique_uuids(self, workflow):
        a = workflow.spawn_instance()
        b = workflow.spawn_instance()
        assert a.uuid != b.uuid


class TestDotNotationGet:
    def test_single_level_dict_key(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["entry"] = Dictionary({"link": String("http://example.com")})
        assert inst["entry.link"].value == "http://example.com"

    def test_multi_level_nested_dicts(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["a"] = Dictionary({"b": Dictionary({"c": String("deep")})})
        assert inst["a.b.c"].value == "deep"

    def test_integer_index_into_variablelist(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["items"] = VariableList([String("first"), String("second")])
        assert inst["items.0"].value == "first"
        assert inst["items.1"].value == "second"

    def test_integer_index_into_stringlist(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["words"] = StringList(["hello", "world"])
        result = inst["words.0"]
        assert isinstance(result, String)
        assert result.value == "hello"

    def test_integer_index_into_variablenamelist(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["names"] = VariableNameList(["foo", "bar"])
        result = inst["names.1"]
        assert isinstance(result, VariablePath)
        assert result.value == "bar"

    def test_missing_dict_key_raises_keyerror(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["d"] = Dictionary({"a": String("x")})
        with pytest.raises(KeyError):
            _ = inst["d.missing"]

    def test_indexing_into_non_container_raises_keyerror(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("flat")
        with pytest.raises(KeyError):
            _ = inst["x.sub"]

    def test_missing_first_segment_raises_keyerror(self, workflow):
        inst = workflow.spawn_instance()
        with pytest.raises(KeyError):
            _ = inst["nonexistent.key"]

    def test_variablepath_key_accepted(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["d"] = Dictionary({"v": Integer(7)})
        assert inst[VariablePath("d.v")].value == 7


class TestDotNotationSet:
    def test_single_level_unchanged(self, workflow):
        inst = workflow.spawn_instance()
        inst["x"] = String("flat")
        assert inst.variables["x"].value == "flat"

    def test_creates_dict_and_sets_key(self, workflow):
        inst = workflow.spawn_instance()
        inst["entry.link"] = String("http://example.com")
        assert isinstance(inst.variables["entry"], Dictionary)
        assert inst.variables["entry"].value["link"].value == "http://example.com"

    def test_sets_key_in_existing_dict(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["entry"] = Dictionary({"title": String("old")})
        inst["entry.title"] = String("new")
        assert inst.variables["entry"].value["title"].value == "new"

    def test_creates_intermediate_dicts(self, workflow):
        inst = workflow.spawn_instance()
        inst["a.b.c"] = Integer(99)
        assert inst.variables["a"].value["b"].value["c"].value == 99

    def test_setting_into_non_dict_intermediate_raises(self, workflow):
        inst = workflow.spawn_instance()
        inst.variables["x"] = String("flat")
        with pytest.raises(TypeError):
            inst["x.key"] = String("val")


STAMP_PATTERN = re.compile(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] ")


def raw_log_lines(inst):
    """The log always ends in a newline, so drop the trailing empty entry."""
    return inst.console_log.split("\n")[:-1]


def log_lines(inst):
    """The logged lines with the leading timestamp (or its indent) taken back off, so a
    test can assert on the message it actually logged."""
    stamp_width = len(datetime.now().strftime("[%Y-%m-%d %H:%M:%S] "))
    stripped = []
    for line in raw_log_lines(inst):
        if STAMP_PATTERN.match(line):
            stripped.append(line[stamp_width:])
        elif line.startswith(" " * stamp_width):
            stripped.append(line[stamp_width:])
        else:
            stripped.append(line)
    return stripped


class TestConsoleLog:
    def test_short_log_is_left_alone(self, workflow):
        inst = workflow.spawn_instance()
        inst.log_line("first")
        inst.log_line("second")
        assert log_lines(inst) == ["first", "second"]

    def test_every_entry_gets_a_timestamp(self, workflow):
        inst = workflow.spawn_instance()
        inst.log_line("first")
        inst.log_line("second")
        assert all(STAMP_PATTERN.match(line) for line in raw_log_lines(inst))

    def test_the_timestamp_is_the_time_the_line_was_logged(self, workflow):
        inst = workflow.spawn_instance()
        before = datetime.now().replace(microsecond=0)
        inst.log_line("something happened")
        after = datetime.now()
        stamped = datetime.strptime(raw_log_lines(inst)[0][1:20], "%Y-%m-%d %H:%M:%S")
        assert before <= stamped <= after

    def test_a_multi_line_entry_is_stamped_once_and_indented(self, workflow):
        inst = workflow.spawn_instance()
        # The whole traceback happened at one moment, so repeating the time on every line
        # of it would be noise - the continuation lines just line up underneath instead
        inst.log_line("Error: it broke\n  because of this\n  and that")
        lines = raw_log_lines(inst)
        assert STAMP_PATTERN.match(lines[0])
        assert not any(STAMP_PATTERN.match(line) for line in lines[1:])
        assert log_lines(inst) == ["Error: it broke", "  because of this", "  and that"]

    def test_a_trailing_newline_does_not_leave_a_blank_indented_line(self, workflow):
        inst = workflow.spawn_instance()
        # traceback.format_exc() hands us a string that already ends in a newline
        inst.log_line("boom\n")
        assert log_lines(inst) == ["boom"]

    def test_log_is_capped(self, workflow):
        inst = workflow.spawn_instance()
        for i in range(200):
            inst.log_line(f"line {i}")
        assert len(log_lines(inst)) == CONSOLE_LOG_MAX_LINES

    def test_cap_keeps_the_most_recent_lines(self, workflow):
        inst = workflow.spawn_instance()
        for i in range(200):
            inst.log_line(f"line {i}")
        lines = log_lines(inst)
        assert lines[-1] == "line 199"
        assert lines[0] == f"line {200 - CONSOLE_LOG_MAX_LINES}"

    def test_a_multi_line_entry_counts_as_many_lines(self, workflow):
        inst = workflow.spawn_instance()
        # Tracebacks arrive as one call holding many lines, so the cap has to count
        # rendered lines rather than the number of log_line calls
        inst.log_line("trace\n" * 200)
        assert len(log_lines(inst)) == CONSOLE_LOG_MAX_LINES

    def test_log_still_ends_with_a_newline_after_trimming(self, workflow):
        inst = workflow.spawn_instance()
        for i in range(200):
            inst.log_line(f"line {i}")
        assert inst.console_log.endswith("\n")

    def test_oversized_log_from_an_old_state_file_is_trimmed_on_load(self, workflow):
        inst = workflow.spawn_instance()
        inst.uuid = "inst-oversized"
        data = inst.json_savable()
        data["console_log"] = "".join(f"old line {i}\n" for i in range(200))
        restored = Instance(workflow.ctx)
        restored.json_loadable(data)
        assert len(log_lines(restored)) == CONSOLE_LOG_MAX_LINES
        assert log_lines(restored)[-1] == "old line 199"
