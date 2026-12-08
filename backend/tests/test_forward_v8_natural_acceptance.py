"""Check live-harness request construction against actual closed DTOs, without IO."""

import ast
from pathlib import Path

import pytest
from pydantic import ValidationError

from laicai.execution.account_routes import ResumeCommand
from laicai.execution.creation_contract import CreationCommand, CreationInput
from laicai.research.strategies.schemas import InstanceCommand


def request_bodies():
    path = Path(__file__).with_name("forward_v8_natural_acceptance.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    exercise = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "exercise"
    )
    env = {
        "released": {"id": "51706be9-16cc-4829-8932-d33c75b2eef6"},
        "token": "1" * 32,
        "create_key": "natural-create-" + "1" * 32,
        "checked": {"check_id": "2" * 64},
        "resume": {"check_id": "3" * 64},
        "instance": {"revision": 1},
    }

    def value(node):
        # Admit only the fixed literal request expressions, never execute imports,
        # calls, attribute access, parent orchestration or a resource entry point.
        allowed = (ast.Dict, ast.Constant, ast.BinOp, ast.Add, ast.Name, ast.Load, ast.Subscript)
        assert all(isinstance(item, allowed) for item in ast.walk(node))
        return eval(compile(ast.Expression(node), str(path), "eval"), {"__builtins__": {}}, env)

    creation = next(
        node.value
        for node in ast.walk(exercise)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "creation" for target in node.targets)
    )
    env["creation"] = value(creation)
    calls = [
        node
        for node in ast.walk(exercise)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "http"
    ]
    result = {"creation": env["creation"]}
    for call in calls:
        if len(call.args) < 3 or not isinstance(call.args[2], ast.Dict):
            continue
        path_node = call.args[1]
        if isinstance(path_node, ast.Constant) and path_node.value == "/api/v1/simulations":
            result["create"] = value(call.args[2])
        elif isinstance(path_node, ast.BinOp) and isinstance(path_node.right, ast.Constant):
            if path_node.right.value == "/resume?scope=fixture":
                result["resume"] = value(call.args[2])
        elif call.args[0].value == "PUT":
            result["instance"] = value(call.args[2])
    return result


def test_natural_requests_match_current_normal_http_contracts():
    bodies = request_bodies()
    assert CreationInput.model_validate(bodies["creation"]).scope == "fixture"
    assert CreationCommand.model_validate(bodies["create"]).confirmed is True
    assert ResumeCommand.model_validate(bodies["resume"]).confirmed is True
    assert InstanceCommand.model_validate(bodies["instance"]).desired_state == "running"


@pytest.mark.parametrize("confirmed", [None, False, "true", 1])
def test_natural_enable_requires_an_actual_explicit_boolean_confirmation(confirmed):
    body = {**request_bodies()["resume"], "confirmed": confirmed}
    with pytest.raises(ValidationError):
        ResumeCommand.model_validate(body)
