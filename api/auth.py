import os
import time
import jwt
import requests
from typing import Optional

# Simple in-memory cache for installation tokens
# Format: { installation_id: {"token": "...", "expires_at": timestamp} }
_token_cache = {}

def get_jwt() -> str:
    """Builds a signed JWT (RS256) for GitHub App authentication."""
    app_id = os.environ.get("GH_APP_ID")
    private_key = os.environ.get("GH_PRIVATE_KEY")
    
    if not app_id or not private_key:
        raise ValueError("GH_APP_ID or GH_PRIVATE_KEY environment variables are missing.")

    # Fix private key formatting if it was passed without literal newlines
    if "\\n" in private_key:
        private_key = private_key.replace("\\n", "\n")

    now = int(time.time())
    
    payload = {
        # issued at time, 60 seconds in the past to allow for clock drift
        "iat": now - 60,
        # JWT expiration time (10 minute maximum total lifetime from iat)
        "exp": now + (9 * 60),
        # GitHub App's identifier
        "iss": app_id
    }
    
    encoded_jwt = jwt.encode(payload, private_key, algorithm="RS256")
    # In PyJWT >= 2.0.0, encode returns a string. If it returns bytes, decode it.
    if isinstance(encoded_jwt, bytes):
        return encoded_jwt.decode("utf-8")
    return encoded_jwt

def get_installation_access_token(installation_id: int) -> Optional[str]:
    """Exchanges a JWT for an installation access token, using an in-memory cache."""
    now = time.time()
    
    # Check cache first
    cached_data = _token_cache.get(installation_id)
    if cached_data and cached_data["expires_at"] > now + 60: # 1 min buffer
        return cached_data["token"]
        
    jwt_token = get_jwt()
    
    url = f"https://api.github.com/app/installations/{installation_id}/access_tokens"
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Accept": "application/vnd.github.v3+json"
    }
    
    response = requests.post(url, headers=headers)
    
    if response.status_code == 201:
        data = response.json()
        token = data.get("token")
        
        # Cache for 55 minutes to be safe (GitHub tokens typically expire in 1 hour)
        expires_in = 55 * 60 
        _token_cache[installation_id] = {
            "token": token,
            "expires_at": now + expires_in
        }
        return token
    else:
        print(f"Failed to get installation token: {response.status_code} {response.text}")
        return None