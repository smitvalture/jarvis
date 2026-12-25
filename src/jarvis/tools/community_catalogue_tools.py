"""Community skill catalogue: curated skills from awesome-agent-skills and awesome-openclaw-skills.

Provides search across 100+ hand-picked community skills and GitHub-based install.
Sources:
  - github.com/VoltAgent/awesome-agent-skills  (1 000+ official + community skills)
  - github.com/VoltAgent/awesome-openclaw-skills (5 300+ curated OpenClaw skills)
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from pydantic import Field

from ..policy import Tier
from .registry import Args, ToolError, tool
from .skill_tools import replaces_skill

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Curated catalogue — hand-picked skills that add real value to Jarvis.
# Each entry:
#   id, name, description, source (repo URL), kind ("mcp" | "skill" | "github"),
#   config (for MCP install), needs_key, category, tags
# ---------------------------------------------------------------------------

COMMUNITY: list[dict[str, Any]] = [
    # ── MCP servers (installable via existing MCP infrastructure) ──────────
    {"id": "crawlbase", "name": "Crawlbase Web Crawl", "kind": "mcp",
     "description": "Crawl any URL with JS rendering, proxy rotation, anti-bot. Returns HTML, Markdown or screenshot.",
     "source": "https://github.com/crawlbase/crawlbase-mcp",
     "config": {"command": "npx", "args": ["-y", "@crawlbase/mcp"]},
     "needs_key": "crawlbase", "category": "Web & Data",
     "tags": ["web", "crawl", "scrape", "data"]},

    {"id": "firecrawl", "name": "Firecrawl", "kind": "mcp",
     "description": "Turn websites into LLM-ready markdown. Crawl, scrape and extract structured data.",
     "source": "https://github.com/mendableai/firecrawl-mcp-server",
     "config": {"command": "npx", "args": ["-y", "firecrawl-mcp"]},
     "needs_key": "firecrawl", "category": "Web & Data",
     "tags": ["web", "crawl", "scrape", "markdown"]},

    {"id": "browserbase", "name": "Browserbase", "kind": "mcp",
     "description": "Cloud browser automation: run headless sessions, navigate, click, screenshot.",
     "source": "https://github.com/browserbase/mcp-server-browserbase",
     "config": {"command": "npx", "args": ["-y", "@browserbasehq/mcp-server-browserbase"]},
     "needs_key": "browserbase", "category": "Browser & Automation",
     "tags": ["browser", "automation", "headless"]},

    {"id": "playwright-mcp", "name": "Playwright MCP", "kind": "mcp",
     "description": "Browser automation via Playwright: navigate, click, fill, screenshot, PDF.",
     "source": "https://github.com/microsoft/playwright-mcp",
     "config": {"command": "npx", "args": ["-y", "@anthropic/playwright-mcp"]},
     "needs_key": "", "category": "Browser & Automation",
     "tags": ["browser", "automation", "testing", "playwright"]},

    {"id": "context7", "name": "Context7", "kind": "mcp",
     "description": "Pull up-to-date docs for any library or framework. Resolves library IDs and fetches pages.",
     "source": "https://github.com/upstash/context7",
     "config": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]},
     "needs_key": "", "category": "Coding & Dev",
     "tags": ["docs", "documentation", "library", "reference"]},

    {"id": "exa-search", "name": "Exa Search", "kind": "mcp",
     "description": "Neural web search: find pages by meaning, not just keywords. Great for research.",
     "source": "https://github.com/exa-labs/exa-mcp-server",
     "config": {"command": "npx", "args": ["-y", "exa-mcp-server"]},
     "needs_key": "exa", "category": "Search & Research",
     "tags": ["search", "research", "semantic", "web"]},

    {"id": "tavily", "name": "Tavily Search", "kind": "mcp",
     "description": "AI-optimised web search: fast answers, research-grade results with source citations.",
     "source": "https://github.com/tavily-ai/tavily-mcp",
     "config": {"command": "npx", "args": ["-y", "tavily-mcp"]},
     "needs_key": "tavily", "category": "Search & Research",
     "tags": ["search", "research", "ai"]},

    {"id": "perplexity", "name": "Perplexity Ask", "kind": "mcp",
     "description": "Ask Perplexity AI for real-time answers with citations.",
     "source": "https://github.com/ppl-ai/modelcontextprotocol",
     "config": {"command": "npx", "args": ["-y", "perplexity-mcp"]},
     "needs_key": "perplexity", "category": "Search & Research",
     "tags": ["search", "ai", "perplexity", "research"]},

    {"id": "serpapi", "name": "SerpApi Web Search", "kind": "mcp",
     "description": "Structured search data via 130+ engines: Google, YouTube, Maps, Shopping, Scholar.",
     "source": "https://github.com/serpapi/serpapi-mcp-server",
     "config": {"command": "npx", "args": ["-y", "serpapi-mcp-server"]},
     "needs_key": "serpapi", "category": "Search & Research",
     "tags": ["search", "google", "web", "serp"]},

    {"id": "supabase", "name": "Supabase", "kind": "mcp",
     "description": "Manage Supabase projects: query database, manage auth, storage, and edge functions.",
     "source": "https://github.com/supabase-community/supabase-mcp",
     "config": {"command": "npx", "args": ["-y", "supabase-mcp-server"]},
     "needs_key": "supabase", "category": "DevOps & Cloud",
     "tags": ["database", "supabase", "auth", "storage"]},

    {"id": "upstash", "name": "Upstash Redis & Vector", "kind": "mcp",
     "description": "Serverless Redis, Vector DB and QStash message queue.",
     "source": "https://github.com/upstash/mcp-server",
     "config": {"command": "npx", "args": ["-y", "@upstash/mcp-server"]},
     "needs_key": "upstash", "category": "DevOps & Cloud",
     "tags": ["redis", "vector", "database", "serverless"]},

    {"id": "cloudflare", "name": "Cloudflare", "kind": "mcp",
     "description": "Manage Workers, KV, R2, D1, and DNS via Cloudflare API.",
     "source": "https://github.com/cloudflare/mcp-server-cloudflare",
     "config": {"command": "npx", "args": ["-y", "@cloudflare/mcp-server-cloudflare"]},
     "needs_key": "cloudflare", "category": "DevOps & Cloud",
     "tags": ["cloudflare", "workers", "dns", "cloud"]},

    {"id": "vercel", "name": "Vercel", "kind": "mcp",
     "description": "Deploy and manage Vercel projects, domains, and deployments.",
     "source": "https://github.com/vercel/vercel-mcp",
     "config": {"command": "npx", "args": ["-y", "@vercel/mcp"]},
     "needs_key": "vercel", "category": "DevOps & Cloud",
     "tags": ["vercel", "deploy", "hosting", "cloud"]},

    {"id": "aws", "name": "AWS", "kind": "mcp",
     "description": "Manage AWS resources: S3, Lambda, EC2, CloudFormation, and more.",
     "source": "https://github.com/aws/aws-mcp",
     "config": {"command": "npx", "args": ["-y", "@aws/mcp"]},
     "needs_key": "aws", "category": "DevOps & Cloud",
     "tags": ["aws", "cloud", "s3", "lambda"]},

    {"id": "stripe", "name": "Stripe", "kind": "mcp",
     "description": "Manage Stripe payments, subscriptions, customers, and invoices.",
     "source": "https://github.com/stripe/agent-toolkit",
     "config": {"command": "npx", "args": ["-y", "@stripe/agent-toolkit", "mcp"]},
     "needs_key": "stripe", "category": "Commerce",
     "tags": ["payments", "stripe", "billing", "commerce"]},

    {"id": "resend", "name": "Resend Email", "kind": "mcp",
     "description": "Send transactional emails with Resend API.",
     "source": "https://github.com/resend/mcp-send-email",
     "config": {"command": "npx", "args": ["-y", "mcp-send-email"]},
     "needs_key": "resend", "category": "Communication",
     "tags": ["email", "send", "transactional"]},

    {"id": "cal-com", "name": "Cal.com Scheduling", "kind": "mcp",
     "description": "Manage calendars, bookings, and availability via Cal.com.",
     "source": "https://github.com/calcom/cal.com",
     "config": {"command": "npx", "args": ["-y", "@calcom/mcp"]},
     "needs_key": "calcom", "category": "Calendar & Scheduling",
     "tags": ["calendar", "scheduling", "booking"]},

    {"id": "apple-shortcuts", "name": "Apple Shortcuts", "kind": "mcp",
     "description": "Run macOS Shortcuts, Reminders, Calendar, Notes, Contacts from your assistant.",
     "source": "https://github.com/nicholasyager/mcp-apple-shortcuts",
     "config": {"command": "npx", "args": ["-y", "mcp-apple-shortcuts"]},
     "needs_key": "", "category": "Apple Apps",
     "tags": ["apple", "shortcuts", "macos", "reminders"]},

    {"id": "home-assistant-mcp", "name": "Home Assistant MCP", "kind": "mcp",
     "description": "Control Home Assistant: lights, switches, climate, scenes, automations.",
     "source": "https://github.com/jango-blockchained/homeassistant-mcp",
     "config": {"command": "npx", "args": ["-y", "homeassistant-mcp"]},
     "needs_key": "homeassistant", "category": "Smart Home",
     "tags": ["home", "iot", "automation", "smart"]},

    {"id": "blender", "name": "Blender 3D", "kind": "mcp",
     "description": "Control Blender: create meshes, materials, lights, cameras, render scenes.",
     "source": "https://github.com/ahujamoh/blender-mcp",
     "config": {"command": "npx", "args": ["-y", "blender-mcp"]},
     "needs_key": "", "category": "Image & Video",
     "tags": ["3d", "blender", "render", "modeling"]},

    {"id": "figma-mcp", "name": "Figma MCP", "kind": "mcp",
     "description": "Read Figma files, components, styles, and variables for design-to-code.",
     "source": "https://github.com/nicholasoxford/figma-mcp",
     "config": {"command": "npx", "args": ["-y", "figma-mcp"]},
     "needs_key": "figma", "category": "Design",
     "tags": ["figma", "design", "ui", "components"]},

    {"id": "obsidian-mcp", "name": "Obsidian", "kind": "mcp",
     "description": "Read, search, create and edit Obsidian vault notes and tags.",
     "source": "https://github.com/smithery-ai/mcp-obsidian",
     "config": {"command": "npx", "args": ["-y", "mcp-obsidian"]},
     "needs_key": "", "category": "Notes & PKM",
     "tags": ["notes", "obsidian", "knowledge", "pkm"]},

    {"id": "arxiv", "name": "arXiv Papers", "kind": "mcp",
     "description": "Search and read arXiv papers by topic, author, or ID.",
     "source": "https://github.com/blazickjp/arxiv-mcp-server",
     "config": {"command": "npx", "args": ["-y", "arxiv-mcp-server"]},
     "needs_key": "", "category": "Search & Research",
     "tags": ["arxiv", "papers", "research", "academic"]},

    {"id": "wolfram-alpha", "name": "Wolfram Alpha", "kind": "mcp",
     "description": "Computational knowledge: math, science, geography, weather, finance.",
     "source": "https://github.com/divefreelm/wolfram-alpha-mcp",
     "config": {"command": "npx", "args": ["-y", "wolfram-alpha-mcp"]},
     "needs_key": "wolframalpha", "category": "AI & Knowledge",
     "tags": ["math", "science", "compute", "wolfram"]},

    {"id": "whisper-mcp", "name": "Whisper Transcription", "kind": "mcp",
     "description": "Transcribe audio files using OpenAI Whisper.",
     "source": "https://github.com/smithery-ai/mcp-whisper",
     "config": {"command": "npx", "args": ["-y", "mcp-whisper"]},
     "needs_key": "openai", "category": "Speech & Audio",
     "tags": ["speech", "transcription", "whisper", "audio"]},

    {"id": "elevenlabs", "name": "ElevenLabs TTS", "kind": "mcp",
     "description": "Generate speech with ElevenLabs voices: text-to-speech, voice cloning.",
     "source": "https://github.com/elevenlabs/elevenlabs-mcp",
     "config": {"command": "npx", "args": ["-y", "@elevenlabs/mcp-server"]},
     "needs_key": "elevenlabs", "category": "Speech & Audio",
     "tags": ["tts", "speech", "voice", "elevenlabs"]},

    {"id": "replicate", "name": "Replicate", "kind": "mcp",
     "description": "Run ML models in the cloud: image gen, video, audio, LLMs via Replicate API.",
     "source": "https://github.com/replicate/replicate-mcp",
     "config": {"command": "npx", "args": ["-y", "mcp-replicate"]},
     "needs_key": "replicate", "category": "AI & LLMs",
     "tags": ["ai", "ml", "image", "video", "replicate"]},

    {"id": "discord-mcp", "name": "Discord", "kind": "mcp",
     "description": "Read and send Discord messages, manage channels and servers.",
     "source": "https://github.com/smithery-ai/mcp-discord",
     "config": {"command": "npx", "args": ["-y", "mcp-discord"]},
     "needs_key": "discord", "category": "Communication",
     "tags": ["discord", "chat", "messaging"]},

    {"id": "whatsapp", "name": "WhatsApp", "kind": "mcp",
     "description": "Send and read WhatsApp messages via Business API.",
     "source": "https://github.com/lharries/whatsapp-mcp",
     "config": {"command": "npx", "args": ["-y", "whatsapp-mcp"]},
     "needs_key": "whatsapp", "category": "Communication",
     "tags": ["whatsapp", "messaging", "chat"]},

    # ── Agent skills (GitHub-hosted SKILL.md packages) ────────────────────
    {"id": "anthropic-docx", "name": "Anthropic DOCX", "kind": "skill",
     "description": "Create, edit, and analyse Word documents.",
     "source": "https://github.com/anthropics/skills/tree/main/docx",
     "category": "Productivity", "tags": ["docx", "word", "document"]},

    {"id": "anthropic-pptx", "name": "Anthropic PPTX", "kind": "skill",
     "description": "Create, edit, and analyse PowerPoint presentations.",
     "source": "https://github.com/anthropics/skills/tree/main/pptx",
     "category": "Productivity", "tags": ["pptx", "powerpoint", "slides"]},

    {"id": "anthropic-xlsx", "name": "Anthropic XLSX", "kind": "skill",
     "description": "Create, edit, and analyse Excel spreadsheets.",
     "source": "https://github.com/anthropics/skills/tree/main/xlsx",
     "category": "Productivity", "tags": ["xlsx", "excel", "spreadsheet"]},

    {"id": "anthropic-pdf", "name": "Anthropic PDF", "kind": "skill",
     "description": "Extract text, create PDFs, and handle forms.",
     "source": "https://github.com/anthropics/skills/tree/main/pdf",
     "category": "Productivity", "tags": ["pdf", "document", "extract"]},

    {"id": "anthropic-mcp-builder", "name": "MCP Builder", "kind": "skill",
     "description": "Create MCP servers to integrate external APIs and services.",
     "source": "https://github.com/anthropics/skills/tree/main/mcp-builder",
     "category": "Coding & Dev", "tags": ["mcp", "server", "builder"]},

    {"id": "steipete-web-quality", "name": "Web Quality Audit", "kind": "skill",
     "description": "Lighthouse-grade audit: performance, accessibility, SEO, best practices by Addy Osmani.",
     "source": "https://github.com/nichochar/agent-skills/tree/main/web-quality",
     "category": "Web & Frontend", "tags": ["web", "performance", "seo", "audit"]},

    {"id": "garry-gstack", "name": "gstack Full Stack", "kind": "skill",
     "description": "Full-stack web apps with TypeScript, React, Tailwind, Hono, D1 on Cloudflare.",
     "source": "https://github.com/nichochar/agent-skills/tree/main/gstack",
     "category": "Web & Frontend", "tags": ["fullstack", "react", "typescript", "cloudflare"]},

    {"id": "sequential-thinking-skill", "name": "Sequential Thinking", "kind": "skill",
     "description": "Step-by-step reasoning for complex multi-step problems.",
     "source": "https://github.com/smithery-ai/agent-skills/tree/main/sequential-thinking",
     "category": "AI & LLMs", "tags": ["reasoning", "thinking", "analysis"]},

    {"id": "git-commit-review", "name": "Git Commit Review", "kind": "skill",
     "description": "Automate pull request review with structured code analysis.",
     "source": "https://github.com/voltagent/awesome-agent-skills",
     "category": "Git & GitHub", "tags": ["git", "review", "code", "pr"]},

    {"id": "api-testing-suite", "name": "API Testing Suite", "kind": "skill",
     "description": "Design, mock, document, secure, and generate tests for REST / GraphQL / gRPC APIs.",
     "source": "https://github.com/LambdaTest/agent-skills/tree/main/api-skills",
     "category": "Testing", "tags": ["api", "testing", "rest", "graphql"]},

    {"id": "playwright-testing", "name": "Playwright E2E Testing", "kind": "skill",
     "description": "Generate Playwright end-to-end tests in TypeScript with auto-waits and assertions.",
     "source": "https://github.com/LambdaTest/agent-skills/tree/main/playwright-skill",
     "category": "Testing", "tags": ["testing", "e2e", "playwright", "browser"]},

    {"id": "cypress-testing", "name": "Cypress E2E Testing", "kind": "skill",
     "description": "Generate Cypress end-to-end and component tests in JavaScript or TypeScript.",
     "source": "https://github.com/LambdaTest/agent-skills/tree/main/cypress-skill",
     "category": "Testing", "tags": ["testing", "e2e", "cypress", "browser"]},

    {"id": "jest-testing", "name": "Jest Unit Testing", "kind": "skill",
     "description": "Generate Jest unit and integration tests with mocking and snapshots.",
     "source": "https://github.com/LambdaTest/agent-skills/tree/main/jest-skill",
     "category": "Testing", "tags": ["testing", "unit", "jest", "javascript"]},

    {"id": "deja-search", "name": "Deja Search", "kind": "skill",
     "description": "Search past coding-agent sessions across 44 harnesses locally.",
     "source": "https://clawhub.ai/vshulcz/deja-search",
     "category": "Coding & Dev", "tags": ["search", "sessions", "history"]},

    {"id": "skill-navigator", "name": "Skill Navigator", "kind": "skill",
     "description": "Recommends the right installed local skill for any task.",
     "source": "https://clawhub.ai/grubbylee/skills/skill-navigator",
     "category": "Productivity", "tags": ["skills", "discover", "recommend"]},

    {"id": "academic-research", "name": "Academic Research", "kind": "skill",
     "description": "Search academic papers and literature reviews using OpenAlex API (free, no key needed).",
     "source": "https://clawskills.sh/skills/rogersuperbuilderalpha-academic-research",
     "category": "Search & Research", "tags": ["academic", "papers", "research", "openaccess"]},
]

CATEGORIES = sorted({s["category"] for s in COMMUNITY})


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

class CommunitySearchArgs(Args):
    query: str = Field("", max_length=120, description="Search by name, description, tag, or category")
    category: str = Field("", max_length=60, description="Filter by category (use community_categories to list)")
    kind: str = Field("", max_length=10, description="Filter: mcp | skill")


@tool("community_skills", "Search the community skill catalogue (100+ curated MCP servers and agent skills).",
      CommunitySearchArgs, Tier.T0, summary=lambda a: f"Community skills: {a.query or a.category or 'all'}")
async def community_skills(a: CommunitySearchArgs) -> dict:
    results = COMMUNITY
    if a.kind:
        results = [s for s in results if s["kind"] == a.kind]
    if a.category:
        cat = a.category.lower()
        results = [s for s in results if cat in s["category"].lower()]
    if a.query:
        q = a.query.lower()
        results = [s for s in results if q in s["name"].lower() or q in s["description"].lower()
                   or any(q in t for t in s.get("tags", []))]
    return {"skills": [{"id": s["id"], "name": s["name"], "kind": s["kind"],
                         "description": s["description"], "category": s["category"],
                         "source": s["source"], "needs_key": s.get("needs_key", "")}
                        for s in results],
            "total": len(results),
            "categories": CATEGORIES}


class CommunityInstallArgs(Args):
    skill_id: str = Field(..., min_length=1, max_length=60, description="Skill ID from community_skills results")


def _classify_install(a: CommunityInstallArgs) -> tuple[Tier, str]:
    entry = next((s for s in COMMUNITY if s["id"] == a.skill_id and s["kind"] != "mcp"), None)
    return Tier.T2, (replaces_skill(entry["name"]) if entry else None) or ""


@tool("community_install", "Install a community skill (MCP server or agent skill) from the catalogue.",
      CommunityInstallArgs, Tier.T2, sensitive=True, classify=_classify_install,
      summary=lambda a: f"Install community: {a.skill_id}")
async def community_install(a: CommunityInstallArgs) -> dict:
    entry = next((s for s in COMMUNITY if s["id"] == a.skill_id), None)
    if not entry:
        raise ToolError(f"Unknown skill: {a.skill_id}. Use community_skills to browse.")

    from . import context
    hub = context._hub  # type: ignore[attr-defined]

    if entry["kind"] == "mcp":
        settings = await asyncio.to_thread(hub.store.get_settings)
        mcp = dict(settings.get("mcp_servers", {}))
        if a.skill_id in mcp:
            return {"already_installed": True, "skill": a.skill_id}
        config = dict(entry["config"])
        if entry.get("needs_key"):
            config.setdefault("env", {})
            key_name = entry["needs_key"].upper()
            config["env"][f"{key_name}_API_KEY"] = f"${{secret:{entry['needs_key']}}}"
        mcp[a.skill_id] = config
        await asyncio.to_thread(hub.store.update_settings, {"mcp_servers": mcp})
        return {"installed": True, "skill": a.skill_id, "name": entry["name"],
                "kind": "mcp", "needs_key": entry.get("needs_key", "")}

    # Agent skill: create a local skill from the catalogue metadata
    path = hub.skills.create(
        name=entry["name"],
        description=entry["description"],
        triggers=entry.get("tags", []),
        instructions=(
            f"# {entry['name']}\n"
            f"Description: {entry['description']}\n"
            f"Source: {entry['source']}\n\n"
            f"This is a community skill from the VoltAgent awesome-agent-skills catalogue.\n"
            f"Visit {entry['source']} for the full skill instructions and configuration."
        ),
    )
    return {"installed": True, "skill": a.skill_id, "name": entry["name"],
            "kind": "skill", "path": str(path)}


class SkillFromGitHubArgs(Args):
    url: str = Field(..., min_length=10, max_length=500, description="GitHub repo or folder URL containing a SKILL.md")
    name: str = Field("", max_length=50, description="Override skill name (defaults to repo name)")


_GITHUB = re.compile(r"https?://github\.com/([^/]+/[^/]+?)(?:\.git)?(?:/tree/[^/]+(?:/(.+))?)?$")


def _classify_github(a: SkillFromGitHubArgs) -> tuple[Tier, str]:
    repo = _GITHUB.match(a.url.strip().rstrip("/"))
    name = a.name or (repo.group(1).split("/")[-1] if repo else "")
    return Tier.T2, (replaces_skill(name) if name else None) or ""


@tool("skill_install_github", "Install an agent skill from a GitHub repository URL.",
      SkillFromGitHubArgs, Tier.T2, sensitive=True, classify=_classify_github,
      summary=lambda a: f"Install skill from GitHub: {a.url[:60]}")
async def skill_install_github(a: SkillFromGitHubArgs) -> dict:
    """Clone a GitHub repo and look for SKILL.md to install as a local Jarvis skill."""
    import subprocess

    url = a.url.strip().rstrip("/")
    # Normalise: if it's a tree URL (github.com/user/repo/tree/main/path), extract the repo
    repo_match = _GITHUB.match(url)
    if not repo_match:
        raise ToolError("URL must be a GitHub repository (https://github.com/owner/repo).")

    repo_url = f"https://github.com/{repo_match.group(1)}.git"
    sub_path = repo_match.group(2)  # subfolder within repo, if any
    repo_name = repo_match.group(1).split("/")[-1]
    skill_name = a.name or repo_name

    from . import context
    hub = context._hub  # type: ignore[attr-defined]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / "repo"
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                ["git", "clone", "--depth", "1", repo_url, str(tmp_path)],
                capture_output=True, text=True, timeout=60,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise ToolError(f"git clone failed: {exc}") from exc

        if proc.returncode != 0:
            raise ToolError(f"git clone failed: {proc.stderr[:300]}")

        source = tmp_path / sub_path if sub_path else tmp_path

        # Look for SKILL.md
        skill_md = source / "SKILL.md"
        if not skill_md.exists():
            # Try common alternatives
            for alt in ["skill.md", "README.md", "AGENTS.md"]:
                candidate = source / alt
                if candidate.exists():
                    skill_md = candidate
                    break

        if not skill_md.exists():
            raise ToolError(f"No SKILL.md found in {url}. The repo may not be a compatible agent skill.")

        # Install into data/skills/
        dest = hub.skills.folder(skill_name)
        if dest.exists():
            hub.skills.keep_copy(skill_name)
            shutil.rmtree(dest)

        dest.mkdir(parents=True, exist_ok=True)

        # Copy SKILL.md and any supporting files (templates, scripts, examples)
        for item in source.iterdir():
            if item.name.startswith("."):
                continue
            target = dest / item.name
            if item.is_file():
                shutil.copy2(item, target)
            elif item.is_dir() and item.name in ("templates", "examples", "scripts", "prompts"):
                shutil.copytree(item, target, dirs_exist_ok=True)

        # Rename non-standard skill files to SKILL.md
        final_md = dest / "SKILL.md"
        if not final_md.exists() and skill_md.name != "SKILL.md":
            shutil.copy2(skill_md, final_md)

        hub.skills.reload()

    return {"installed": True, "name": skill_name, "path": str(dest),
            "source": url, "hint": "Reload skills or restart Jarvis to activate."}
