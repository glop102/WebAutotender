import asyncio
import pytest
from pipeline_backend.procedure_runner import ProcedureRunner
from pipeline_backend.commands import CommandReturnStatus
from pipeline_backend.workflows import Workflow, RunStates, ProcessingStep
from pipeline_backend.instances import Instance
from pipeline_backend.variables import String, Integer, Float, VariablePath
from pipeline_backend.manager import PipelineManager
from pipeline_backend.commands import Commands
from tests.test_instance import STAMP_PATTERN


@pytest.fixture
def workflow(mgr):
    wf = Workflow(mgr.ctx)
    wf.uuid = "wf-runner-test"
    wf.name = "Runner Test"
    mgr.ctx.workflows[wf.uuid] = wf
    return wf


class TestStepAdvancement:
    async def test_success_advances_step(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=String("first")),
            ProcessingStep("log", msg=String("second")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Success in result
        assert inst.processing_step == ("start", 1)

    async def test_yield_stops_loop(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("yield_for_seconds", num_seconds=Integer(60)),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Yield in result
        assert inst.state != RunStates.Error  # stopped for yield, not error
        assert inst.processing_step == ("start", 1)

    async def test_keep_position_does_not_advance_step(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("jump_to_procedure", procedure_name=String("start")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Success in result
        assert CommandReturnStatus.Keep_Position in result
        assert inst.processing_step == ("start", 0)

    async def test_jump_to_other_procedure_changes_proc_and_step(self, workflow):
        workflow.procedures["other"] = []
        workflow.procedures["start"] = [
            ProcessingStep("jump_to_procedure", procedure_name=String("other")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        await runner.run_single_step()
        assert inst.processing_step == ("other", 0)


class TestErrorConditions:
    async def test_missing_procedure_marks_error(self, workflow):
        inst = workflow.spawn_instance()
        inst.processing_step = ("nonexistent_proc", 0)
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_out_of_bounds_step_marks_error(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=String("only step")),
        ]
        inst = workflow.spawn_instance()
        inst.processing_step = ("start", 99)
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_unknown_command_marks_error(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("no_such_command_exists"),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_empty_command_name_marks_error(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep(),  # command_name defaults to ""
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_wrong_arg_count_marks_error(self, workflow):
        # log expects one arg (msg), passing none
        workflow.procedures["start"] = [
            ProcessingStep("log"),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_orphan_instance_marks_error(self, mgr):
        inst = Instance(mgr.ctx)
        inst.uuid = "orphan"
        inst.workflow_uuid = "workflow-that-does-not-exist"
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_error_command_marks_instance_error(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("error", msg=String("deliberate error")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error


class TestMathEdgeCases:
    async def test_division_by_zero_marks_error(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("math_divide",
                           first=Float(1.0),
                           second=Float(0.0),
                           output_variable=VariablePath("r")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_string_arg_to_math_add_marks_error(self, workflow):
        # String cannot be coerced to Integer|Float, runner should reject it
        workflow.procedures["start"] = [
            ProcessingStep("math_add",
                           first=String("a"),
                           second=String("b"),
                           output_variable=VariablePath("r")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error


class TestVariableResolution:
    async def test_variablename_dereferenced_from_instance(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=VariablePath("my_msg")),
        ]
        inst = workflow.spawn_instance()
        inst.variables["my_msg"] = String("dereffed message")
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Success in result
        assert "dereffed message" in inst.console_log

    async def test_variablename_derefs_from_workflow_constant(self, workflow):
        workflow.constants["greeting"] = String("hello from constant")
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=VariablePath("greeting")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Success in result
        assert "hello from constant" in inst.console_log

    async def test_integer_passes_as_integer_or_float(self, workflow):
        # yield_for_seconds accepts Integer|Float — Integer should pass directly
        workflow.procedures["start"] = [
            ProcessingStep("yield_for_seconds", num_seconds=Integer(1)),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        await runner.run_single_step()
        assert inst.state != RunStates.Error

    async def test_successful_coercion_passes_arg_to_command(self, workflow):
        # log expects String; Integer(42) should coerce to String("42") and succeed
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=Integer(42)),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Success in result
        assert "42" in inst.console_log

    async def test_incompatible_type_marks_error(self, workflow):
        # yield_for_seconds needs Integer|Float; String("abc") cannot be coerced
        workflow.procedures["start"] = [
            ProcessingStep("yield_for_seconds", num_seconds=String("not a number")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error

    async def test_missing_variable_name_marks_error(self, workflow):
        # VariablePath pointing to a var that doesn't exist anywhere
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=VariablePath("does_not_exist")),
        ]
        inst = workflow.spawn_instance()
        runner = ProcedureRunner(inst)
        result = await runner.run_single_step()
        assert CommandReturnStatus.Error in result
        assert inst.state == RunStates.Error


class TestPauseInterruptsALoopingProcedure:
    """A procedure can loop forever without ever returning Yield. Nothing detects that,
    so pausing has to be able to break the run loop between steps - otherwise the
    instance is unstoppable and the UI shows a state it is not actually in."""

    @pytest.fixture
    def looping_workflow(self, workflow):
        workflow.procedures["start"] = [
            ProcessingStep("jump_to_procedure", procedure_name=String("start")),
        ]
        return workflow

    async def _run_then(self, inst, mutate):
        """Start the instance, apply mutate() once it is looping, and require it to stop."""
        run = asyncio.create_task(ProcedureRunner(inst).run_instance_until_yield())
        await asyncio.sleep(0)
        mutate()
        try:
            await asyncio.wait_for(asyncio.shield(run), timeout=5)
        except asyncio.TimeoutError:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            pytest.fail("the run loop ignored the pause and kept spinning")

    async def test_pausing_the_instance_stops_the_loop(self, looping_workflow):
        inst = looping_workflow.spawn_instance()
        await self._run_then(inst, lambda: setattr(inst, "state", RunStates.Paused))
        assert inst.state == RunStates.Paused

    async def test_pausing_the_workflow_stops_the_loop(self, looping_workflow):
        inst = looping_workflow.spawn_instance()
        await self._run_then(inst, lambda: setattr(looping_workflow, "state", RunStates.Paused))

    async def test_deleting_the_workflow_stops_the_loop(self, looping_workflow, mgr):
        inst = looping_workflow.spawn_instance()
        await self._run_then(inst, lambda: mgr.ctx.workflows.pop(looping_workflow.uuid))

    async def test_the_instance_resumes_where_it_stopped(self, looping_workflow):
        inst = looping_workflow.spawn_instance()
        await self._run_then(inst, lambda: setattr(inst, "state", RunStates.Paused))
        assert inst.processing_step == ("start", 0)

    async def test_a_finite_procedure_still_runs_to_the_end(self, workflow):
        """The pause check must not cut a normal run short."""
        workflow.procedures["start"] = [
            ProcessingStep("log", msg=String("a")),
            ProcessingStep("log", msg=String("b")),
            ProcessingStep("yield_for_seconds", num_seconds=Integer(60)),
        ]
        inst = workflow.spawn_instance()
        await ProcedureRunner(inst).run_instance_until_yield()
        assert inst.processing_step == ("start", 3)
        assert inst.state == RunStates.Running

    async def test_other_instances_keep_running_alongside_a_looping_one(self, mgr, looping_workflow):
        """sleep(0) puts the looping task at the back of the ready queue each step, so a
        procedure that never yields slows the others down but does not starve them."""
        worker = Workflow(mgr.ctx)
        worker.uuid = "wf-worker"
        mgr.ctx.workflows[worker.uuid] = worker
        worker.procedures["start"] = [
            ProcessingStep("math_add", first=VariablePath("n"), second=Integer(1),
                           output_variable=VariablePath("n")),
        ] * 50 + [ProcessingStep("yield_for_seconds", num_seconds=Integer(60))]

        workers = []
        for _ in range(2):
            inst = worker.spawn_instance()
            inst["n"] = Integer(0)
            workers.append(inst)

        spinner = looping_workflow.spawn_instance()
        spin = asyncio.create_task(ProcedureRunner(spinner).run_instance_until_yield())
        try:
            await asyncio.wait_for(
                asyncio.gather(*(ProcedureRunner(i).run_instance_until_yield() for i in workers)),
                timeout=5,
            )
        finally:
            spin.cancel()
            await asyncio.gather(spin, return_exceptions=True)

        assert [i["n"].value for i in workers] == [50, 50]


class TestErrorLogFormatting:
    """The first line of a log entry is the one carrying the timestamp, so the error
    headline has to land there rather than being pushed down by a stack trace."""

    def _first_line(self, inst):
        return inst.console_log.split("\n")[0]

    async def test_a_thrown_exception_puts_the_headline_on_the_stamped_line(self, workflow, monkeypatch):
        def explode(instance, msg):
            raise RuntimeError("boom from inside the command")
        monkeypatch.setattr(Commands, "get_command_by_name", lambda name: explode)
        workflow.procedures["start"] = [ProcessingStep("log", msg=String("hi"))]
        inst = workflow.spawn_instance()
        result = await ProcedureRunner(inst).run_single_step()

        assert CommandReturnStatus.Error in result
        first = self._first_line(inst)
        assert STAMP_PATTERN.match(first)
        assert "Exception thrown by the command" in first
        # the trace and the instance dump are still there, just underneath
        assert "boom from inside the command" in inst.console_log
        assert str(inst.uuid) in inst.console_log

    async def test_a_missing_command_does_not_stamp_a_blank_first_line(self, workflow):
        workflow.procedures["start"] = [ProcessingStep("no_such_command_exists")]
        inst = workflow.spawn_instance()
        await ProcedureRunner(inst).run_single_step()

        first = self._first_line(inst)
        assert STAMP_PATTERN.match(first)
        assert "Unable to find the command" in first

    async def test_one_error_produces_exactly_one_timestamp(self, workflow):
        # the message and the instance dump are a single event and must share one stamp
        workflow.procedures["start"] = [ProcessingStep("no_such_command_exists")]
        inst = workflow.spawn_instance()
        await ProcedureRunner(inst).run_single_step()

        lines = inst.console_log.split("\n")[:-1]
        assert len([l for l in lines if STAMP_PATTERN.match(l)]) == 1
        assert len(lines) > 1  # the dump really did get logged, just unstamped
