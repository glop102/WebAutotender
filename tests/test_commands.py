import pytest
from datetime import datetime, timedelta
from pipeline_backend.commands import CommandReturnStatus
from pipeline_backend.commands_builtin import (
    log, error,
    set_variable_value, set_variable_value_in_another_instance, save_uuid_to_variables,
    math_add, math_subtract, math_multiply, math_divide,
    jump_to_procedure, goto_if_equal, goto_if_not_equal, goto_if_first_larger,
    yield_for_seconds, yield_for_minutes,
    pause_this_instance, delete_this_instance, make_new_instance,
)
from pipeline_backend.workflows import Workflow, RunStates
from pipeline_backend.instances import Instance
from pipeline_backend.variables import WorkVariable, String, Integer, Float, VariablePath, VariableNameList, StringList, Dictionary
from pipeline_backend.manager import PipelineManager


@pytest.fixture
def workflow(mgr):
    wf = Workflow(mgr.ctx)
    wf.uuid = "wf-cmd-test"
    wf.name = "Command Test"
    mgr.ctx.workflows[wf.uuid] = wf
    return wf


@pytest.fixture
def instance(workflow):
    return workflow.spawn_instance()


class TestLog:
    def test_returns_success(self, instance):
        assert log(instance, String("hello")) == CommandReturnStatus.Success

    def test_appends_to_console_log(self, instance):
        log(instance, String("test message"))
        assert "test message" in instance.console_log

    def test_multiple_calls_accumulate(self, instance):
        log(instance, String("line 1"))
        log(instance, String("line 2"))
        assert "line 1" in instance.console_log
        assert "line 2" in instance.console_log


class TestError:
    def test_returns_error_status(self, instance):
        assert error(instance, String("bad")) == CommandReturnStatus.Error

    def test_appends_to_console_log(self, instance):
        error(instance, String("something went wrong"))
        assert "something went wrong" in instance.console_log


class TestSetVariableValue:
    def test_sets_instance_variable(self, instance):
        result = set_variable_value(instance, VariablePath("x"), Integer(42))
        assert result == CommandReturnStatus.Success
        assert instance.variables["x"].value == 42

    def test_overwrites_existing_variable(self, instance):
        instance.variables["x"] = String("old")
        set_variable_value(instance, VariablePath("x"), String("new"))
        assert instance.variables["x"].value == "new"

    def test_set_in_another_instance(self, workflow, instance):
        other = workflow.spawn_instance()
        result = set_variable_value_in_another_instance(
            instance, String(other.uuid), VariablePath("shared"), Integer(99)
        )
        assert result == CommandReturnStatus.Success
        assert other.variables["shared"].value == 99

    def test_set_in_nonexistent_instance_errors(self, instance):
        result = set_variable_value_in_another_instance(
            instance, String("no-such-uuid"), VariablePath("x"), Integer(1)
        )
        assert result == CommandReturnStatus.Error

    def test_save_uuid_stores_uuid_string(self, instance):
        result = save_uuid_to_variables(instance)
        assert result == CommandReturnStatus.Success
        assert instance.variables["uuid"].value == instance.uuid


class TestMath:
    def test_add_integers(self, instance):
        instance.variables["r"] = Integer(0)
        math_add(instance, Integer(3), Integer(4), VariablePath("r"))
        assert instance.variables["r"].value == 7

    def test_subtract_integers(self, instance):
        instance.variables["r"] = Integer(0)
        math_subtract(instance, Integer(10), Integer(4), VariablePath("r"))
        assert instance.variables["r"].value == 6

    def test_multiply_integers(self, instance):
        instance.variables["r"] = Integer(0)
        math_multiply(instance, Integer(3), Integer(4), VariablePath("r"))
        assert instance.variables["r"].value == 12

    def test_divide_floats(self, instance):
        instance.variables["r"] = Float(0.0)
        math_divide(instance, Float(10.0), Float(4.0), VariablePath("r"))
        assert instance.variables["r"].value == 2.5

    def test_add_floats_that_do_not_land_whole_stays_float(self, instance):
        instance.variables["r"] = Float(0.0)
        math_add(instance, Float(1.5), Float(2.75), VariablePath("r"))
        assert type(instance.variables["r"]) == Float
        assert instance.variables["r"].value == 4.25

    def test_float_result_on_a_whole_number_becomes_an_integer(self, instance):
        instance.variables["r"] = Float(0.0)
        math_add(instance, Float(1.5), Float(2.5), VariablePath("r"))
        assert type(instance.variables["r"]) == Integer
        assert instance.variables["r"].value == 4

    def test_mixed_operands_pick_the_type_from_the_result(self, instance):
        """The output type used to be taken from the first operand, so an Integer could
        end up holding a float and get truncated by the next save/restore."""
        instance.variables["r"] = Integer(0)
        math_add(instance, Integer(3), Float(0.5), VariablePath("r"))
        assert type(instance.variables["r"]) == Float
        assert instance.variables["r"].value == 3.5
        assert instance.variables["r"].is_valid()

    def test_result_survives_a_save_restore_round_trip(self, instance):
        instance.variables["r"] = Integer(0)
        math_add(instance, Integer(3), Float(0.5), VariablePath("r"))
        restored = WorkVariable()
        restored.json_loadable(instance.variables["r"].json_savable())
        assert restored.value == 3.5

    def test_float_drift_still_counts_as_whole(self, instance):
        """0.1 * 3 * 10 lands on 3.0000000000000004, not 3.0 - within epsilon it is whole."""
        instance.variables["r"] = Float(0.0)
        math_multiply(instance, Float(0.1), Integer(3), VariablePath("r"))
        assert type(instance.variables["r"]) == Float
        math_multiply(instance, Float(instance.variables["r"].value), Integer(10), VariablePath("r"))
        assert type(instance.variables["r"]) == Integer
        assert instance.variables["r"].value == 3

    def test_division_that_divides_evenly_becomes_an_integer(self, instance):
        instance.variables["r"] = Float(0.0)
        math_divide(instance, Integer(10), Integer(2), VariablePath("r"))
        assert type(instance.variables["r"]) == Integer
        assert instance.variables["r"].value == 5

    def test_integer_operands_stay_integer(self, instance):
        instance.variables["r"] = Float(0.0)
        math_multiply(instance, Integer(3), Integer(4), VariablePath("r"))
        assert type(instance.variables["r"]) == Integer

    def test_non_finite_result_stays_float(self, instance):
        instance.variables["r"] = Integer(0)
        math_multiply(instance, Float(1e308), Float(10.0), VariablePath("r"))
        assert type(instance.variables["r"]) == Float

    def test_all_math_return_success(self, instance):
        instance.variables["r"] = Integer(0)
        assert math_add(instance, Integer(1), Integer(1), VariablePath("r")) == CommandReturnStatus.Success
        assert math_subtract(instance, Integer(1), Integer(1), VariablePath("r")) == CommandReturnStatus.Success
        assert math_multiply(instance, Integer(1), Integer(1), VariablePath("r")) == CommandReturnStatus.Success
        assert math_divide(instance, Float(1.0), Float(1.0), VariablePath("r")) == CommandReturnStatus.Success


class TestControlFlow:
    def test_jump_to_procedure_changes_processing_step(self, workflow, instance):
        workflow.procedures["other"] = []
        result = jump_to_procedure(instance, String("other"))
        assert result == CommandReturnStatus.Success | CommandReturnStatus.Keep_Position
        assert instance.processing_step == ("other", 0)

    def test_jump_to_nonexistent_procedure_errors(self, instance):
        result = jump_to_procedure(instance, String("nonexistent"))
        assert result == CommandReturnStatus.Error

    def test_goto_if_equal_jumps_when_equal(self, workflow, instance):
        workflow.procedures["target"] = []
        result = goto_if_equal(instance, String("target"), Integer(5), Integer(5))
        assert result == CommandReturnStatus.Success | CommandReturnStatus.Keep_Position
        assert instance.processing_step == ("target", 0)

    def test_goto_if_equal_continues_when_not_equal(self, instance):
        result = goto_if_equal(instance, String("target"), Integer(5), Integer(6))
        assert result == CommandReturnStatus.Success
        assert instance.processing_step == ("start", 0)

    def test_goto_if_equal_string_comparison(self, workflow, instance):
        workflow.procedures["target"] = []
        result = goto_if_equal(instance, String("target"), String("abc"), String("abc"))
        assert result == CommandReturnStatus.Success | CommandReturnStatus.Keep_Position

    def test_goto_if_equal_deref_variable_name(self, workflow, instance):
        workflow.procedures["target"] = []
        instance.variables["val"] = Integer(7)
        goto_if_equal(instance, String("target"), VariablePath("val"), Integer(7))
        assert instance.processing_step == ("target", 0)

    def test_goto_if_not_equal_jumps_when_not_equal(self, workflow, instance):
        workflow.procedures["target"] = []
        result = goto_if_not_equal(instance, String("target"), Integer(3), Integer(5))
        assert result == CommandReturnStatus.Success | CommandReturnStatus.Keep_Position

    def test_goto_if_not_equal_continues_when_equal(self, instance):
        result = goto_if_not_equal(instance, String("target"), Integer(5), Integer(5))
        assert result == CommandReturnStatus.Success
        assert instance.processing_step == ("start", 0)

    def test_goto_if_first_larger_jumps_when_larger(self, workflow, instance):
        workflow.procedures["target"] = []
        result = goto_if_first_larger(instance, String("target"), Integer(10), Integer(5))
        assert result == CommandReturnStatus.Success | CommandReturnStatus.Keep_Position
        assert instance.processing_step == ("target", 0)

    def test_goto_if_first_larger_continues_when_smaller(self, instance):
        result = goto_if_first_larger(instance, String("target"), Integer(3), Integer(5))
        assert result == CommandReturnStatus.Success
        assert instance.processing_step == ("start", 0)

    def test_goto_if_first_larger_continues_when_equal(self, instance):
        result = goto_if_first_larger(instance, String("target"), Integer(5), Integer(5))
        assert result == CommandReturnStatus.Success


class TestYield:
    def test_yield_for_seconds_returns_yield(self, instance):
        before = datetime.now()
        result = yield_for_seconds(instance, Integer(30))
        assert result == CommandReturnStatus.Yield
        assert instance.next_processing_time > before + timedelta(seconds=29)

    def test_yield_for_minutes_returns_yield(self, instance):
        before = datetime.now()
        result = yield_for_minutes(instance, Integer(5))
        assert result == CommandReturnStatus.Yield
        assert instance.next_processing_time > before + timedelta(minutes=4)

    def test_yield_for_seconds_accepts_float(self, instance):
        result = yield_for_seconds(instance, Float(1.5))
        assert result == CommandReturnStatus.Yield


class TestInstanceLifecycle:
    def test_pause_sets_paused_state(self, instance):
        result = pause_this_instance(instance)
        assert result == CommandReturnStatus.Yield
        assert instance.state == RunStates.Paused

    def test_delete_removes_from_global_instances(self, mgr, instance):
        uuid = instance.uuid
        assert uuid in mgr.ctx.instances
        result = delete_this_instance(instance)
        assert result == CommandReturnStatus.Yield
        assert uuid not in mgr.ctx.instances

    def test_delete_orphan_not_in_global_returns_error(self, mgr):
        inst = Instance(mgr.ctx)
        inst.uuid = "orphan-not-registered"
        result = delete_this_instance(inst)
        assert result == CommandReturnStatus.Error


class TestMakeNewInstance:
    def _target(self, mgr, uuid, **setup_vars):
        wf = Workflow(mgr.ctx)
        wf.uuid = uuid
        wf.name = f"Target-{uuid}"
        for name, var in setup_vars.items():
            wf.setup_variables[name] = var
        mgr.ctx.workflows[uuid] = wf
        return wf

    def _spawned(self, mgr, uuid):
        return [i for i in mgr.ctx.instances.values() if i.workflow_uuid == uuid]

    def test_spawns_instance_in_target_workflow(self, mgr, workflow, instance):
        self._target(mgr, "target-wf")
        result = make_new_instance(instance, String("target-wf"), Dictionary({}), VariableNameList([]))
        assert result == CommandReturnStatus.Success
        assert len(self._spawned(mgr, "target-wf")) == 1

    def test_passes_concrete_setup_var_to_new_instance(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-concrete", name=String("default"))
        make_new_instance(instance, String("target-wf-concrete"), Dictionary({"name": String("custom")}), VariableNameList([]))
        spawned = self._spawned(mgr, "target-wf-concrete")
        assert len(spawned) == 1
        assert spawned[0].variables["name"].value == "custom"

    def test_nonexistent_workflow_uuid_returns_error(self, instance):
        result = make_new_instance(instance, String("no-such-uuid"), Dictionary({}), VariableNameList([]))
        assert result == CommandReturnStatus.Error

    def test_unknown_key_in_setup_vars_returns_error(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-val")
        result = make_new_instance(instance, String("target-wf-val"), Dictionary({"unknown": Integer(1)}), VariableNameList([]))
        assert result == CommandReturnStatus.Error

    def test_do_not_deref_key_not_in_setup_vars_returns_error(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-dnd-val", count=Integer(0))
        result = make_new_instance(
            instance, String("target-wf-dnd-val"),
            Dictionary({"count": Integer(1)}),
            VariableNameList(["not_in_dict"]),
        )
        assert result == CommandReturnStatus.Error

    def test_absent_setup_var_uses_workflow_default(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-default", count=Integer(99))
        make_new_instance(instance, String("target-wf-default"), Dictionary({}), VariableNameList([]))
        spawned = self._spawned(mgr, "target-wf-default")
        assert len(spawned) == 1
        assert spawned[0].variables["count"].value == 99

    def test_concrete_value_matching_dest_type_passes_through(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-passthrough", count=Integer(0))
        make_new_instance(instance, String("target-wf-passthrough"), Dictionary({"count": Integer(7)}), VariableNameList([]))
        spawned = self._spawned(mgr, "target-wf-passthrough")
        assert spawned[0].variables["count"].value == 7

    def test_varname_resolved_to_dest_type(self, mgr, workflow, instance):
        instance.variables["num"] = Integer(5)
        self._target(mgr, "target-wf-deref", count=Integer(0))
        make_new_instance(instance, String("target-wf-deref"), Dictionary({"count": VariablePath("num")}), VariableNameList([]))
        spawned = self._spawned(mgr, "target-wf-deref")
        assert spawned[0].variables["count"].value == 5

    def test_multi_level_varname_resolution(self, mgr, workflow, instance):
        instance.variables["alias"] = VariablePath("num")
        instance.variables["num"] = Integer(42)
        self._target(mgr, "target-wf-multilevel", count=Integer(0))
        make_new_instance(instance, String("target-wf-multilevel"), Dictionary({"count": VariablePath("alias")}), VariableNameList([]))
        spawned = self._spawned(mgr, "target-wf-multilevel")
        assert spawned[0].variables["count"].value == 42

    def test_varname_resolved_via_global_variables(self, mgr, workflow, instance):
        mgr.ctx.variables["global_num"] = Integer(99)
        self._target(mgr, "target-wf-global", count=Integer(0))
        make_new_instance(instance, String("target-wf-global"), Dictionary({"count": VariablePath("global_num")}), VariableNameList([]))
        spawned = self._spawned(mgr, "target-wf-global")
        assert spawned[0].variables["count"].value == 99

    def test_varname_passes_through_when_dest_type_is_varname(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-vn", ref=VariablePath("placeholder"))
        result = make_new_instance(
            instance, String("target-wf-vn"),
            Dictionary({"ref": VariablePath("something")}),
            VariableNameList([]),
        )
        assert result == CommandReturnStatus.Success
        spawned = self._spawned(mgr, "target-wf-vn")
        assert type(spawned[0].variables["ref"]) == VariablePath
        assert spawned[0].variables["ref"].value == "something"

    def test_do_not_deref_prevents_resolution(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-dnd", ref=Integer(0))
        result = make_new_instance(
            instance, String("target-wf-dnd"),
            Dictionary({"ref": VariablePath("missing")}),
            VariableNameList(["ref"]),
        )
        assert result == CommandReturnStatus.Success
        spawned = self._spawned(mgr, "target-wf-dnd")
        assert type(spawned[0].variables["ref"]) == VariablePath
        assert spawned[0].variables["ref"].value == "missing"

    def test_dangling_reference_returns_error(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-dangle", count=Integer(0))
        result = make_new_instance(
            instance, String("target-wf-dangle"),
            Dictionary({"count": VariablePath("no_such_var")}),
            VariableNameList([]),
        )
        assert result == CommandReturnStatus.Error

    def test_wrong_concrete_type_returns_error(self, mgr, workflow, instance):
        self._target(mgr, "target-wf-wrongtype", count=Integer(0))
        result = make_new_instance(
            instance, String("target-wf-wrongtype"),
            Dictionary({"count": String("hello")}),
            VariableNameList([]),
        )
        assert result == CommandReturnStatus.Error


class TestRegex:
    def test_first_match_returns_success(self, instance):
        import asyncio
        from builtin_addons.string_operations import str_regex_firstMatch
        result = asyncio.run(str_regex_firstMatch(instance, String(r"\d+"), String("abc 123 def"), VariablePath("out")))
        assert result == CommandReturnStatus.Success
        assert instance.variables["out"].value == "123"

    def test_first_match_no_match_returns_error(self, instance):
        import asyncio
        from builtin_addons.string_operations import str_regex_firstMatch
        result = asyncio.run(str_regex_firstMatch(instance, String(r"\d+"), String("no digits here"), VariablePath("out")))
        assert result == CommandReturnStatus.Error

    def test_match_all_returns_list(self, instance):
        import asyncio
        from builtin_addons.string_operations import str_regex_matchAll
        result = asyncio.run(str_regex_matchAll(instance, String(r"\d+"), String("1 and 2 and 3"), VariablePath("out")))
        assert result == CommandReturnStatus.Success
        assert isinstance(instance.variables["out"], StringList)
        assert instance.variables["out"].value == ["1", "2", "3"]

    def test_match_all_no_matches_returns_empty_list(self, instance):
        import asyncio
        from builtin_addons.string_operations import str_regex_matchAll
        result = asyncio.run(str_regex_matchAll(instance, String(r"\d+"), String("no digits"), VariablePath("out")))
        assert result == CommandReturnStatus.Success
        assert instance.variables["out"].value == []
