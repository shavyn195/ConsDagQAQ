import asyncio
import json
import re
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
# from langchain.prompts import PromptTemplate
from langchain_core.prompts import PromptTemplate
import os
import sys
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import utils


def _format_fragments_for_prompt(nl_fragments):
    """
    Accept either plain fragment strings or role-aware fragment records.
    Role-aware records should look like:
      {"fragment": "process_is_active", "role": "precondition"}
    """
    if nl_fragments and isinstance(nl_fragments[0], dict):
        return json.dumps(nl_fragments, indent=2)
    return "\n".join(nl_fragments)


# New function: map a list of NL fragments to tool IDs
async def get_grounding_for_fragments(nl_fragments):
    """
    Given a list of NL fragments, map each to the correct MCP tool ID or resource URI.
    """
    client = MultiServerMCPClient({
        "my_devices": {
            "url": "http://localhost:3000/mcp",
            "transport": "streamable_http"
        }
    })
    mcp_tools = await client.get_tools()
    tool_info = "\n".join([f"- {t.name}: {t.description}" for t in mcp_tools])
    resource_info = await get_resource_info(client, "my_devices")

    llm = ChatOpenAI(model="gpt-4.1", temperature=0, openai_api_key=utils.API_KEY)
    grounding_prompt = PromptTemplate.from_template("""
    You are mapping natural language logic fragments to MCP affordances.

    Fragments may be provided as plain strings, or as JSON records with:
    - fragment: the natural language logic fragment
    - role: either "precondition" or "action"

    Use the role as the primary grounding signal:
    - role="precondition" means the fragment is an observed state, trigger, guard, or condition.
      Map it to a sensor/property/status-reading tool, usually a get_* tool.
      If it describes a WoT event trigger, map it to the corresponding event resource URI.
      If it describes a state produced by an action, map to the observable state reader plus the expected value.
      Example: "process_is_active" as a precondition should map to an observable status reader with the expected value, not to the command that starts the process.
    - role="action" means the fragment is a command or desired effect.
      Map it to the corresponding actuator command, write property, or invoke action tool.

    General rules:
    - If a fragment describes an action without role context, map it to the corresponding actuator command.
    - If a fragment describes a state or sensor reading without role context, map it to the corresponding state property or sensor tool.
    - Do not map a precondition/trigger/guard to a command tool when an observable get_* tool can represent that state.
    - Do not map an action/output to a passive state reader.

    Available Tools:
    {tools}

    Available Resources:
    {resources}

    Fragments:
    {fragments}

    Output ONLY a JSON map from each fragment to its MCP tool ID or MCP resource URI.
    Example Output:
    {{
        "device_should_start": "startDevice_example",
        "device_should_stop": "stopDevice_example",
        "measured_value_above_threshold": "get_value_example > 26",
        "event_has_occurred": "wot://ExampleThing/events/exampleEvent"
    }}
    """)

    fragments_str = _format_fragments_for_prompt(nl_fragments)
    chain = grounding_prompt | llm
    response = await chain.ainvoke({"tools": tool_info, "resources": resource_info, "fragments": fragments_str})
    # print("LLM response content:", response.content)
    content = response.content.strip()
    # Try to extract JSON from a Markdown code block
    match = re.search(r"```(?:json)?\s*([\s\S]+?)\s*```", content)
    if match:
        json_str = match.group(1)
    else:
        json_str = content  # fallback if not in code block

    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        print("Failed to parse LLM response as JSON:", content)
        raise

async def get_resource_info(client, server_name):
    try:
        async with client.session(server_name) as session:
            resources = await session.list_resources()
        lines = []
        for resource in resources.resources:
            uri = str(getattr(resource, "uri", ""))
            name = getattr(resource, "name", "") or uri
            description = getattr(resource, "description", "") or ""
            lines.append(f"- {uri}: {name}. {description}")
        return "\n".join(lines) if lines else "(none)"
    except Exception as exc:
        return f"(resource discovery unavailable: {exc})"

def enrich_grounding_map_with_comparisons(grounding_map):
    """
    For each NL fragment in the grounding map, if it contains a numeric comparison,
    append the comparison to the tool ID for use in LTL generation.
    """
    enriched = {}
    for nl, tool_id in grounding_map.items():
        if not tool_id:
            continue
        nl_lower = nl.lower()
        # Find a number in the NL fragment
        match = re.search(r'(\d+(\.\d+)?)', nl_lower)
        if match:
            threshold = match.group(1)
            base_tool_id = tool_id.split()[0]  # Remove any existing comparison
            if "exceed" in nl_lower or "above" in nl_lower or "greater" in nl_lower:
                enriched[nl] = f"{base_tool_id} > {threshold}"
            elif "below" in nl_lower or "less" in nl_lower:
                enriched[nl] = f"{base_tool_id} < {threshold}"
            elif "equal" in nl_lower or "is" in nl_lower:
                enriched[nl] = f"{base_tool_id} == {threshold}"
            else:
                enriched[nl] = base_tool_id
        else:
            enriched[nl] = tool_id
    return enriched

if __name__ == "__main__":
    prompt = "Start the device if the trigger condition is observed."
    grounding_map = asyncio.run(get_grounding_from_server(prompt))
    print(json.dumps(enrich_grounding_map_with_comparisons, indent=2))
