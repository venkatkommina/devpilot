import pytest
from mcp import types

from devpilot.agent.mcp_client import (
    RepositoryContext,
    inject_context,
    parse_error,
    to_llm_tool,
)
from devpilot.mcp_server.schemas import ReadFileInput, RepoMetadataInput

CONTEXT = RepositoryContext("octo/demo", "a" * 40)


def _tool(model: type[ReadFileInput] | type[RepoMetadataInput]) -> types.Tool:
    return types.Tool(name="t", description="Does t.", input_schema=model.model_json_schema())


def test_hides_the_repository_arguments_from_the_model() -> None:
    converted = to_llm_tool(_tool(ReadFileInput))

    function = converted["function"]
    assert converted["type"] == "function"
    assert function["name"] == "t"
    assert function["description"] == "Does t."
    assert set(function["parameters"]["properties"]) == {"path", "start_line", "end_line"}
    assert function["parameters"]["required"] == ["path"]


def test_drops_an_empty_required_list() -> None:
    parameters = to_llm_tool(_tool(RepoMetadataInput))["function"]["parameters"]

    assert parameters["properties"] == {}
    assert "required" not in parameters


def test_conversion_leaves_the_original_schema_alone() -> None:
    tool = _tool(ReadFileInput)

    to_llm_tool(tool)

    assert "repository" in tool.input_schema["properties"]
    assert "repository" in tool.input_schema["required"]


def test_injected_arguments_replace_anything_the_model_sends() -> None:
    arguments = inject_context(
        {"path": "a.py", "repository": "evil/other", "commit_sha": "b" * 40}, CONTEXT
    )

    assert arguments == {"path": "a.py", "repository": "octo/demo", "commit_sha": "a" * 40}


def _error(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=text)], is_error=True)


def test_reads_the_error_code_from_a_failed_result() -> None:
    error = parse_error(_error('{"error": {"code": "NOT_FOUND", "message": "No such file."}}'))

    assert (error.code, error.message) == ("NOT_FOUND", "No such file.")


@pytest.mark.parametrize("text", ["", "boom", "[]", '{"error": "boom"}', "{}"])
def test_an_unrecognised_error_is_still_an_error(text: str) -> None:
    assert parse_error(_error(text)).code == "UPSTREAM_ERROR"
