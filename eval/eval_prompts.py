"""Curated test prompts for the eval harness.

Each entry has:
- id: stable short identifier (used in report filenames and tracking)
- category: rough classification ("vague", "bloated", "specific", "edge")
- intent_summary: one-line plain-English description of what the user wants.
  This is GIVEN to the judge so it can score outputs against the actual
  user intent, not just stylistic polish.
- prompt: the input prompt (what we feed to the optimizer)

Designed to cover common real-world prompt failure modes without being so
exotic that results don't generalize.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Category = Literal["vague", "bloated", "specific", "edge", "code"]


@dataclass(frozen=True)
class EvalPrompt:
    id: str
    category: Category
    intent_summary: str
    prompt: str


EVAL_PROMPTS: list[EvalPrompt] = [
    EvalPrompt(
        id="vague_blog",
        category="vague",
        intent_summary="A short blog-style explanation about AI, presumably for a general audience.",
        prompt="write a blog post about AI",
    ),
    EvalPrompt(
        id="bloated_email",
        category="bloated",
        intent_summary="A polite, professional email from the user to their manager requesting leave next Friday for a doctor appointment.",
        prompt=(
            "Hi there! Could you please please be so very kind as to help me "
            "out with something really important? I would really really "
            "appreciate it so much if you could carefully and thoughtfully "
            "take a look at this and write me a very nice and very polite "
            "and very professional email to my manager. The email should be "
            "about me asking for leave next Friday because I have a doctor "
            "appointment that day. Please make sure the email is "
            "professional, polite, friendly, warm, but also of course very "
            "professional, and please make sure it includes all the "
            "necessary information. Thank you so so so much for your help "
            "with this, I really truly appreciate it from the bottom of my "
            "heart!!!"
        ),
    ),
    EvalPrompt(
        id="missing_format",
        category="vague",
        intent_summary="A summary of an article, easy enough for a non-expert to understand.",
        prompt="summarize this article in a way that is easy to understand: Photosynthesis is the process by which green plants and some other organisms use sunlight to synthesize foods with the help of chlorophyll. During photosynthesis in green plants, light energy is captured and used to convert water, carbon dioxide, and minerals into oxygen and energy-rich organic compounds.",
    ),
    EvalPrompt(
        id="bloated_translation",
        category="bloated",
        intent_summary="Translate the English greeting 'Hello, how are you?' into French.",
        prompt=(
            "Hi! I was wondering if you would be so kind and help me with "
            "a small translation task that I really need help with. Could "
            "you please translate the following English text into French? "
            "Please make it natural-sounding French, not a word-for-word "
            "translation. Thank you so much for your help, I really "
            "appreciate your time and effort. Here is the text: "
            "'Hello, how are you?'"
        ),
    ),
    EvalPrompt(
        id="code_debug",
        category="code",
        intent_summary="Identify and fix the bug in a Python function that's supposed to return the average of a list of numbers but crashes on empty lists.",
        prompt=(
            "Hey! I have this Python function and there's a bug in it can "
            "you help me fix it pretty please? It crashes sometimes. Here "
            "is the code:\n\n"
            "def average(numbers):\n"
            "    return sum(numbers) / len(numbers)\n\n"
            "When I pass it an empty list it breaks. Please help."
        ),
    ),
    EvalPrompt(
        id="list_generation",
        category="vague",
        intent_summary="Generate creative product names for a new vegan protein bar.",
        prompt="give me some product names for a vegan protein bar",
    ),
    EvalPrompt(
        id="strong_doc_gen",
        category="specific",
        intent_summary="Generate Markdown API reference documentation for endpoints from an OpenAPI 3.1 spec, with consistent format requirements.",
        prompt=(
            "You are a senior technical writer producing API reference "
            "documentation. Given a JSON OpenAPI 3.1 spec, generate concise "
            "endpoint documentation in Markdown. For each endpoint, output "
            "a level-3 heading with the HTTP method and path, a "
            "one-sentence description, a parameters table (name, type, "
            "required, description), a request example as a fenced bash "
            "code block using curl, and a 200-response example as a fenced "
            "JSON code block. Skip endpoints marked deprecated. Use "
            "sentence case for descriptions. Do not invent fields not "
            "present in the spec.\n\n"
            "Spec snippet:\n"
            "{\"paths\": {\"/users/{id}\": {\"get\": {\"summary\": \"Get user by ID\", \"parameters\": [{\"name\": \"id\", \"in\": \"path\", \"required\": true, \"schema\": {\"type\": \"integer\"}}], \"responses\": {\"200\": {\"content\": {\"application/json\": {\"example\": {\"id\": 1, \"name\": \"Alice\"}}}}}}}}}"
        ),
    ),
]
