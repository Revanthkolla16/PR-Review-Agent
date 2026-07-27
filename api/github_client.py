import requests
from typing import Optional, Dict, Any

COMMENT_MARKER = "<!-- pr-review-agent-comment -->"

def get_pr_diff(repo: str, pr_number: int, token: str) -> str:
    """Fetch the diff for a pull request as a string."""
    url = f"https://api.github.com/repos/{repo}/pulls/{pr_number}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.v3.diff"
    }
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    return response.text

def get_pr_meta(repo: str, pr_number: int, token: str) -> Dict[str, Any]:
    """Fetch PR metadata (title, body, author, etc.)."""
    url = f"https://api.github.com/repos/{repo}/pulls/{pr_number}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    data = response.json()
    return {
        "title": data.get("title", ""),
        "body": data.get("body") or "",
        "user": data.get("user", {}).get("login", ""),
        "head_sha": data.get("head", {}).get("sha", ""),
        "base_sha": data.get("base", {}).get("sha", ""),
        "html_url": data.get("html_url", "")
    }

def find_existing_comment(repo: str, pr_number: int, token: str) -> Optional[Dict[str, Any]]:
    """Scan issue comments on the PR to find an existing bot comment containing the hidden marker."""
    url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    params = {"per_page": 100}
    
    response = requests.get(url, headers=headers, params=params)
    response.raise_for_status()
    
    comments = response.json()
    for comment in comments:
        if COMMENT_MARKER in comment.get("body", ""):
            return comment
            
    return None

def post_or_update_comment(repo: str, pr_number: int, token: str, body: str) -> Dict[str, Any]:
    """Post a new comment or update an existing comment if the hidden marker is present."""
    # Ensure marker is in the comment body
    if COMMENT_MARKER not in body:
        body = f"{body}\n\n{COMMENT_MARKER}"
        
    existing_comment = find_existing_comment(repo, pr_number, token)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    
    if existing_comment:
        comment_id = existing_comment["id"]
        url = f"https://api.github.com/repos/{repo}/issues/comments/{comment_id}"
        response = requests.patch(url, headers=headers, json={"body": body})
    else:
        url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
        response = requests.post(url, headers=headers, json={"body": body})
        
    response.raise_for_status()
    return response.json()
