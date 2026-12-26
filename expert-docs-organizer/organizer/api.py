"""Claude API 호출. 이력서·프로필의 '글자'만 보내며, 파일이나 그림은 보내지 않는다."""
from __future__ import annotations

import json

from .config import Config

# 요청이 정책상 거절되면 다른 모델로 자동 재시도하는 서버 기능
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ApiFailure(RuntimeError):
    pass


class ApiStop(RuntimeError):
    """더 진행해도 소용없는 오류(인증 실패 등)."""


def make_client(cfg: Config):
    import anthropic

    return anthropic.Anthropic(api_key=cfg.api_key) if cfg.api_key else anthropic.Anthropic()


def call_json(client, cfg: Config, system: str, user: str, schema: dict, effort: str | None = None) -> dict:
    """정해진 형식(JSON 스키마)의 답을 받아 dict로 돌려준다."""
    import anthropic

    last = ""
    for _ in range(2):
        try:
            resp = client.beta.messages.create(
                model=cfg.api_model,
                max_tokens=16000,
                betas=[_FALLBACK_BETA],
                fallbacks="default",
                system=system,
                output_config={
                    "effort": effort or cfg.api_effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.AuthenticationError as e:
            raise ApiStop("API 인증 실패 — 로그인 또는 API 키를 확인하세요.") from e
        except anthropic.PermissionDeniedError as e:
            raise ApiStop(f"API 권한 없음: {e.message}") from e
        except anthropic.NotFoundError as e:
            raise ApiStop(f"모델 이름을 확인하세요({cfg.api_model}): {e.message}") from e
        except anthropic.RateLimitError as e:
            raise ApiFailure("요청 한도 초과 — 잠시 뒤 다시 실행하세요.") from e
        except anthropic.APIStatusError as e:
            raise ApiFailure(f"API 오류 {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ApiFailure("네트워크 오류 — 인터넷 연결을 확인하세요.") from e
        if resp.stop_reason == "end_turn":
            text = next((b.text for b in reversed(resp.content) if b.type == "text"), "")
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                last = "답이 JSON 형식이 아님"
                continue
        last = f"답을 쓸 수 없음({resp.stop_reason})"
        if resp.stop_reason != "schema_enforcement_failed":
            break
    raise ApiFailure(last)
