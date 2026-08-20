# To break the circular dependencies with Instance, we do this other import style along with the __future__ to allow delayed type checking so everything is imported before the checking happens
from __future__ import annotations
from enum import Enum
from copy import deepcopy,copy
from uuid import uuid4
import pipeline_backend.variables as variables
import pipeline_backend.instances as instances
from pipeline_backend.context import PipelineContext


class RunStates(Enum):
    Running = 0
    Paused = 1
    Error = 2

class ProcessingStep:
    command_name: str
    variables: dict[str, variables.WorkVariable]
    def __init__(self,command_name:str="",**kwargs)->None:
        self.command_name = command_name
        for vals in kwargs.values():
            assert(issubclass(vals.__class__,variables.WorkVariable))
        self.variables = kwargs
    def __str__(self) -> str:
        return f"ProcessingStep - {self.command_name} - {len(self.variables)} variables"
    def __repr__(self)->str:
        sss = self.__str__()
        for var_name in self.variables:
            sss += f"\n    {var_name} = {self.variables[var_name]}"
        return sss
    
    def json_savable(self) -> dict:
        data = {
            'command_name': copy(self.command_name),
            'variables': {}
        }
        for var_name in self.variables:
            data['variables'][var_name] = self.variables[var_name].json_savable()
        return data

    def json_loadable(self, data: dict) -> None:
        self.command_name = data['command_name']
        for var_name in data['variables']:
            var = variables.WorkVariable()
            var.json_loadable(data['variables'][var_name])
            self.variables[var_name] = var

class Workflow:
    name: str
    uuid: str
    constants: dict[str, variables.WorkVariable]
    # The values of these are the defaults when making a new instance for the workflow, and are copied to the instance
    setup_variables: dict[str, variables.WorkVariable]
    procedures: dict[str, list[ProcessingStep]]

    # On startup and on set from the web UI, we will revalidate that everything looks correct
    # If something looks incorrect, we will mark it as invalid and skip processing
    state: RunStates

    # A free space for a user to leave notes for whatever reason. Probably a description of the workflow and reminder of how it works.
    user_notes: str

    ctx: PipelineContext

    def __init__(self, ctx: PipelineContext) -> None:
        self.ctx = ctx
        self.name = ""
        self.uuid = ""
        self.constants = {}
        self.setup_variables = {}
        self.procedures = {"start": []}
        self.state = RunStates.Running
        self.user_notes = ""

    def __deepcopy__(self, memo: dict) -> Workflow:
        """Copy the workflow's own data while continuing to share the pipeline context.

        ctx is the one shared PipelineContext holding every workflow, every instance
        and all the globals. Letting deepcopy recurse into it would duplicate the
        whole pipeline state every time something takes a copy of a single workflow
        (the web UI does so for each design draft), and the copy would end up wired
        to a detached context that no longer tracks reality.
        """
        clone = self.__class__(self.ctx)
        memo[id(self)] = clone
        clone.name = self.name
        clone.uuid = self.uuid
        clone.state = self.state
        clone.user_notes = self.user_notes
        clone.constants = deepcopy(self.constants, memo)
        clone.setup_variables = deepcopy(self.setup_variables, memo)
        clone.procedures = deepcopy(self.procedures, memo)
        return clone

    def spawn_instance(self, setup_var_non_defaults: dict[str, variables.WorkVariable] = {}) -> instances.Instance:
        """Create a new Instance with some variables. The setup variables are optional, and if not everything is specified, will be filled with defaults as setup in the workflow. Can also be used to shadow values that are constants in the parent workflow."""
        #Note: Make sure Variables are a copy that we give to the instance, so the instance permuting does not change future workflow defaults
        new = instances.Instance(self.ctx)
        new.uuid = str(uuid4())
        new.workflow_uuid = str(self.uuid)

        # Start with all defaults and then apply overrides - technically wastes making extra copies that are thrown away, but we should not be copying all the much
        new.variables = deepcopy(self.setup_variables)
        for varname in setup_var_non_defaults:
            new.variables[varname] = deepcopy(setup_var_non_defaults[varname])

        if self.uuid in self.ctx.workflows:
            self.ctx.instances[new.uuid] = new
        return new

    def get_instances(self) -> list[instances.Instance]:
        return [i for i in self.ctx.instances.values() if i.workflow_uuid == self.uuid]

    def __str__(self) -> str:
        return f"Workflow \"{self.name}\" - {self.state.name}"

    def __repr__(self) -> str:
        sss = self.__str__()
        sss += f"\n    {len(self.constants)} constants - {len(self.setup_variables)} setup_variables"
        for varname in self.constants:
            sss += f"\n    C:{varname} = {self.constants[varname]}"
        for varname in self.setup_variables:
            sss += f"\n    S:{varname} = {self.setup_variables[varname]}"
        for proc_name in self.procedures:
            sss += f"\n    Proc: {proc_name} - {len(self.procedures[proc_name])}"
        return sss
    
    def json_savable(self) -> dict:
        return {
            'name': copy(self.name),
            'state': copy(self.state.name),
            'uuid': copy(self.uuid),
            'user_notes': copy(self.user_notes),
            'constants':       {name:v.json_savable() for name,v in self.constants.items()},
            'setup_variables': {name:v.json_savable() for name,v in self.setup_variables.items()},
            'procedures':      {name:[step.json_savable() for step in proc] for name,proc in self.procedures.items()}
        }

    def json_loadable(self, data: dict) -> None:
        self.name = data['name']
        self.uuid = data['uuid']
        self.state = RunStates[data['state']]
        self.user_notes = data['user_notes']
        for var_name in data['constants']:
            var = variables.WorkVariable()
            var.json_loadable(data['constants'][var_name])
            self.constants[var_name] = var
        for var_name in data['setup_variables']:
            var = variables.WorkVariable()
            var.json_loadable(data['setup_variables'][var_name])
            self.setup_variables[var_name] = var
        for proc_name in data['procedures']:
            proc_steps:list[ProcessingStep] = []
            for step_data in data['procedures'][proc_name]:
                step = ProcessingStep()
                step.json_loadable(step_data)
                proc_steps.append(step)
            self.procedures[proc_name] = proc_steps
    