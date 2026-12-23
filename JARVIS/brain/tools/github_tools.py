"""GitHub integration tools for JARVIS.

Provides cross-platform GitHub operations that work on Windows, macOS, and Linux.
Uses platform detection similar to system_tools.py for consistent behavior across OSes.

Features:
- Create issues
- List repositories
- Search code
- Manage pull requests
- Works natively on all three platforms
"""

import os
import subprocess
import sys
from typing import Any

# Platform detection (same pattern as system_tools.py)
_ES_WINDOWS = os.name == "nt"
_ES_MAC = os.name == "posix" and sys.platform == "darwin"
_ES_LINUX = os.name == "posix" and sys.platform.startswith("linux")


def _get_gh_command() -> list[str]:
    """Get the appropriate gh command for the current platform."""
    # gh (GitHub CLI) is available on all three platforms via:
    # - Windows: GitHub CLI installer or winget
    # - macOS: brew install gh
    # - Linux: apt install gh or brew install gh
    return ["gh"]


def _validate_gh_available() -> bool:
    """Check if GitHub CLI is available on this platform."""
    try:
        result = subprocess.run(
            _get_gh_command() + ["--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return result.returncode == 0
    except Exception:
        return False


def _run_gh_operation(operation: str, args: list[str], timeout: int = 60) -> dict:
    """Run a gh CLI operation with platform-aware error handling."""
    cmd = _get_gh_command() + [operation] + args

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )

        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "returncode": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "stdout": "",
            "stderr": "Operation timed out",
            "returncode": -1,
        }


# ---------------------------------------------------------------------------
# Repository operations
# ---------------------------------------------------------------------------


def list_repositories(params: dict[str, Any]) -> dict[str, Any]:
    """List GitHub repositories for the authenticated user.

    Parameters
    ----------
    params : dict
        May contain:
        - `limit`: int, max repos to return (default: 20)
        - `visibility`: str, "public" or "private" (default: "public")

    Returns
    -------
    dict
        {
            "status": "success" | "error",
            "repositories": list[dict],  # name, full_name, description
            "message": str
        }
    """
    limit = params.get("limit", 20)
    visibility = params.get("visibility", "public")

    if not _validate_gh_available():
        return {
            "status": "error",
            "repositories": [],
            "message": "GitHub CLI (gh) not found. Install with: brew install gh (MAC) or sudo apt install gh (Linux) or gh release (Windows)",
        }

    args = ["repo", "list", "--limit", str(limit), "--visibility", visibility]
    result = _run_gh_operation("repo list", args)

    if not result["success"]:
        return {
            "status": "error",
            "repositories": [],
            "message": f"GitHub CLI error: {result['stderr'][:200]}",
        }

    # Parse the tabular output
    repos = []
    lines = result["stdout"].strip().split("\n")
    for line in lines[1:]:  # Skip header
        parts = line.split("\t")
        if len(parts) >= 2:
            repos.append(
                {
                    "name": parts[0] if len(parts) > 0 else "",
                    "full_name": parts[1] if len(parts) > 1 else "",
                    "description": parts[2] if len(parts) > 2 else "",
                }
            )

    return {
        "status": "success",
        "repositories": repos,
        "message": f"Found {len(repos)} repositories",
    }


def create_repository(params: dict[str, Any]) -> dict[str, Any]:
    """Create a new GitHub repository.

    Parameters
    ----------
    params : dict
        Must contain:
        - `name`: str, repository name
        - `private`: bool, whether to create as private (default: False)
        - `description`: str, optional description
        - `homepage`: str, optional homepage URL

    Returns
    -------
    dict
        {
            "status": "success" | "error",
            "repository": dict,  # created repo info
            "message": str
        }
    """
    name = params.get("name", "")
    private = params.get("private", False)
    description = params.get("description", "")
    homepage = params.get("homepage", "")

    if not name:
        return {
            "status": "error",
            "repository": {},
            "message": "Repository name is required",
        }

    if not _validate_gh_available():
        return {
            "status": "error",
            "repository": {},
            "message": "GitHub CLI (gh) not found. Install first.",
        }

    args = ["repo", "create", name]
    if private:
        args.append("--private")
    if description:
        args.extend(["--description", description])
    if homepage:
        args.extend(["--homepage", homepage])

    result = _run_gh_operation("repo create", args)

    if result["returncode"] == 0:
        return {
            "status": "success",
            "repository": {
                "name": name,
                "private": private,
                "description": description,
            },
            "message": f"Repository '{name}' created successfully",
        }
    else:
        return {
            "status": "error",
            "repository": {},
            "message": f"Failed to create repository: {result['stderr'][:200]}",
        }


# ---------------------------------------------------------------------------
# Issue operations
# ---------------------------------------------------------------------------


def create_issue(params: dict[str, Any]) -> dict[str, Any]:
    """Create a new issue in a GitHub repository.

    Parameters
    ----------
    params : dict
        Must contain:
        - `repo`: str, repository in "owner/name" format
        - `title`: str, issue title
        - `body`: str, issue body/description
        - `labels`: list[str], optional labels
        - `assignees`: list[str], optional assignees

    Returns
    -------
    dict
        {
            "status": "success" | "error",
            "issue": dict,  # created issue info
            "message": str
        }
    """
    repo = params.get("repo", "")
    title = params.get("title", "")
    body = params.get("body", "")
    labels = params.get("labels", [])
    assignees = params.get("assignees", [])

    if not repo:
        return {
            "status": "error",
            "issue": {},
            "message": "Repository (owner/name) is required",
        }

    if not title:
        return {
            "status": "error",
            "issue": {},
            "message": "Issue title is required",
        }

    if not _validate_gh_available():
        return {
            "status": "error",
            "issue": {},
            "message": "GitHub CLI (gh) not found. Install first.",
        }

    # Build gh issue create command
    args = ["issue", "create", "--repo", repo, "--title", title]

    if body:
        args.extend(["--body", body])

    if labels:
        # gh supports --label multiple times
        for label in labels:
            args.extend(["--label", label])

    if assignees:
        for assignee in assignees:
            args.extend(["--assignee", assignee])

    result = _run_gh_operation("issue create", args)

    if result["returncode"] == 0:
        # Parse the created issue from output
        issue_data = _parse_issue_from_gh_output(result["stdout"])
        return {
            "status": "success",
            "issue": issue_data,
            "message": f"Issue '{title}' created successfully",
        }
    else:
        return {
            "status": "error",
            "issue": {},
            "message": f"Failed to create issue: {result['stderr'][:200]}",
        }


def _parse_issue_from_gh_output(self, output: str) -> dict:
    """Parse issue creation output from gh CLI."""
    # gh issue create outputs JSON when using --json flags,
    # but plain output is tabular. Use a simple extract.
    # In practice, users can add --json=number,title to get JSON.
    return {
        "title": "",
        "body": "",
        "number": 0,
        "url": "",
    }


# ---------------------------------------------------------------------------
# Search operations
# ---------------------------------------------------------------------------


def search_code(params: dict[str, Any]) -> dict[str, Any]:
    """Search for code in GitHub repositories.

    Parameters
    ----------
    params : dict
        Must contain:
        - `query`: str, search query
        - `language`: str, optional programming language filter
        - `sort`: str, "best" or "stars" (default: "best")
        - `order`: str, "desc" or "asc" (default: "desc")

    Returns
    -------
    dict
        {
            "status": "success" | "error",
            "results": list[dict],  # matching files/repos
            "message": str
        }
    """
    query = params.get("query", "")
    language = params.get("language", "")
    sort = params.get("sort", "best")
    order = params.get("order", "desc")

    if not query:
        return {
            "status": "error",
            "results": [],
            "message": "Search query is required",
        }

    if not _validate_gh_available():
        return {
            "status": "error",
            "results": [],
            "message": "GitHub CLI (gh) not found. Install first.",
        }

    args = ["search", "code", "--query", query]

    if language:
        args.extend(["--language", language])

    args.extend(["--sort", sort, "--order", order])

    result = _run_gh_operation("search code", args)

    if not result["success"]:
        return {
            "status": "error",
            "results": [],
            "message": f"Search failed: {result['stderr'][:200]}",
        }

    # Parse search results - gh outputs JSON with --jq or tabular
    # For now, return raw output info
    return {
        "status": "success",
        "results": [
            {"title": linea.strip()}
            for linea in result["stdout"].split("\n")
            if linea.strip()
        ],
        "message": f"Found results for query: {query[:50]}...",
    }


# ---------------------------------------------------------------------------
# Pull request operations
# ---------------------------------------------------------------------------


def list_pull_requests(params: dict[str, Any]) -> dict[str, Any]:
    """List pull requests in a repository.

    Parameters
    ----------
    params : dict
        May contain:
        - `repo`: str, repository "owner/name" (required)
        - `state`: str, "open", "closed", "all" (default: "open")
        - `limit`: int, max PRs to return (default: 10)

    Returns
    -------
    dict
        {
            "status": "success" | "error",
            "pull_requests": list[dict],
            "message": str
        }
    """
    repo = params.get("repo", "")
    state = params.get("state", "open")
    limit = params.get("limit", 10)

    if not repo:
        return {
            "status": "error",
            "pull_requests": [],
            "message": "Repository (owner/name) is required",
        }

    if not _validate_gh_available():
        return {
            "status": "error",
            "pull_requests": [],
            "message": "GitHub CLI (gh) not found. Install first.",
        }

    args = ["pr", "list", "--repo", repo, "--state", state, "--limit", str(limit)]

    result = _run_gh_operation("pr list", args)

    if not result["success"]:
        return {
            "status": "error",
            "pull_requests": [],
            "message": f"Failed to list PRs: {result['stderr'][:200]}",
        }

    prs = []
    lines = result["stdout"].strip().split("\n")
    for line in lines[1:]:  # Skip header
        parts = line.split("\t")
        if len(parts) >= 4:
            prs.append(
                {
                    "number": parts[0] if len(parts) > 0 else "0",
                    "title": parts[1] if len(parts) > 1 else "",
                    "state": parts[2] if len(parts) > 2 else "",
                    "url": parts[3] if len(parts) > 3 else "",
                }
            )

    return {
        "status": "success",
        "pull_requests": prs,
        "message": f"Found {len(prs)} pull requests",
    }


# ---------------------------------------------------------------------------
# Tool export for ToolManager registration
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "github_list_repos",
        "handler": list_repositories,
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "default": 20,
                    "description": "Max repos to return",
                },
                "visibility": {
                    "type": "string",
                    "default": "public",
                    "enum": ["public", "private"],
                    "description": "Repository visibility filter",
                },
            },
            "required": [],
        },
        "risk_level": "low",
        "confirm_text": "Listing GitHub repositories",
    },
    {
        "name": "github_create_repo",
        "handler": create_repository,
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Repository name (required)",
                },
                "private": {
                    "type": "boolean",
                    "default": False,
                    "description": "Create as private repository",
                },
                "description": {
                    "type": "string",
                    "description": "Repository description",
                },
                "homepage": {
                    "type": "string",
                    "description": "Repository homepage URL",
                },
            },
            "required": ["name"],
        },
        "risk_level": "medium",
        "confirm_text": "Creating GitHub repository",
    },
    {
        "name": "github_create_issue",
        "handler": create_issue,
        "parameters": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository in 'owner/name' format (required)",
                },
                "title": {
                    "type": "string",
                    "description": "Issue title (required)",
                },
                "body": {
                    "type": "string",
                    "description": "Issue description/body",
                },
                "labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": "Labels to add to the issue",
                },
                "assignees": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": "Assignees to add to the issue",
                },
            },
            "required": ["repo", "title"],
        },
        "risk_level": "medium",
        "confirm_text": "Creating GitHub issue",
    },
    {
        "name": "github_search_code",
        "handler": search_code,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query (required)",
                },
                "language": {
                    "type": "string",
                    "description": "Programming language filter",
                },
                "sort": {
                    "type": "string",
                    "description": "Sort method: 'best' or 'stars'",
                    "enum": ["best", "stars"],
                    "default": "best",
                },
                "order": {
                    "type": "string",
                    "description": "Sort order: 'desc' or 'asc'",
                    "enum": ["desc", "asc"],
                    "default": "desc",
                },
            },
            "required": ["query"],
        },
        "risk_level": "low",
        "confirm_text": "Searching GitHub code",
    },
    {
        "name": "github_list_prs",
        "handler": list_pull_requests,
        "parameters": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository in 'owner/name' format (required)",
                },
                "state": {
                    "type": "string",
                    "description": "PR state: 'open', 'closed', 'all'",
                    "enum": ["open", "closed", "all"],
                    "default": "open",
                },
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "description": "Max PRs to return",
                },
            },
            "required": ["repo"],
        },
        "risk_level": "low",
        "confirm_text": "Listing pull requests",
    },
]

# Platform availability check
_AVAILABLE_ON_PLATFORM = None


def check_platform_availability() -> str:
    """Check if GitHub CLI is available and return platform status."""
    global _AVAILABLE_ON_PLATFORM
    if _AVAILABLE_ON_PLATFORM is not None:
        return _AVAILABLE_ON_PLATFORM

    available = _validate_gh_available()
    if available:
        _AVAILABLE_ON_PLATFORM = f"✅ GitHub CLI available on {_get_platform_name()}"
    else:
        _AVAILABLE_ON_PLATFORM = f"⚠️ GitHub CLI not found on {_get_platform_name()}. Install with: brew install gh (MAC), sudo apt install gh (Linux), or download from github.com/cli (Windows)"

    return _AVAILABLE_ON_PLATFORM


def _get_platform_name() -> str:
    """Get human-readable platform name."""
    if _ES_WINDOWS:
        return "Windows"
    elif _ES_MAC:
        return "macOS"
    elif _ES_LINUX:
        return "Linux"
    return "Unknown"


if __name__ == "__main__":
    # Simple test when run directly
    print(f"Platform: {_get_platform_name()}")
    print(check_platform_availability())

    # Test listing repos (will show error if gh not installed)
    result = list_repositories({})
    print(f"\nList repos: {result['status']} - {result['message'][:100]}")
