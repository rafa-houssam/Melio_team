"""Every tool the Executor can call, in one place. A new tool registers here with its own argument model;
no contract change is needed.

Owner: Developer B.
"""

from __future__ import annotations

from wb import llm_tools
from wb.tools import TOOLS, ToolSpec

LLM_TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("extract_facts",
                 "List the facts stated in a request field, an attachment or a unit (dates, parties, amounts), "
                 "each with a verbatim quote.",
                 llm_tools.ExtractFactsArgs, llm_tools.extract_facts),
        ToolSpec("extract_requirements",
                 "Checklist of what the original request asks for, one item per part. Call it first.",
                 llm_tools.ExtractRequirementsArgs, llm_tools.extract_requirements),
    )
}

ALL_TOOLS: dict[str, ToolSpec] = {**TOOLS, **LLM_TOOLS}
