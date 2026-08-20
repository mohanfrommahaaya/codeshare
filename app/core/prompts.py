"""Prompt management"""
import json
import os
from typing import Dict, Optional
from app.config import settings
import logging

logger = logging.getLogger(__name__)


class PromptManager:
    """Manager for LLM prompts"""

    def __init__(self):
        self._prompts = None
        self._prompts_path: Optional[str] = None
        self._prompts_mtime = None

    def _resolve_prompts_path(self) -> str:
        prompts_path = settings.PROMPTS_FILE
        if os.path.exists(prompts_path):
            return prompts_path
        current_file = os.path.abspath(__file__)
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(current_file)))
        prompts_path = os.path.join(project_root, settings.PROMPTS_FILE)
        if not os.path.exists(prompts_path):
            raise FileNotFoundError(
                f"Prompts file not found at: {settings.PROMPTS_FILE} or {prompts_path}\n"
                f"Current directory: {os.getcwd()}\n"
                f"Looking for file at: {prompts_path}"
            )
        return prompts_path

    def load_prompts(self) -> Dict:
        """Load prompts from JSON file; reload automatically when the file changes."""
        prompts_path = self._resolve_prompts_path()
        try:
            mtime = os.path.getmtime(prompts_path)
        except OSError:
            mtime = None

        if self._prompts is None or mtime != self._prompts_mtime or prompts_path != self._prompts_path:
            logger.info(f"Loading prompts from: {prompts_path}")
            with open(prompts_path, "r", encoding="utf-8") as f:
                self._prompts = json.load(f)
            self._prompts_path = prompts_path
            self._prompts_mtime = mtime
            logger.info(f"Loaded {len(self._prompts)} prompts: {list(self._prompts.keys())}")

        return self._prompts

    def get_prompt(self, prompt_name: str, **kwargs) -> str:
        """Get a prompt by name and format it with kwargs"""
        prompts = self.load_prompts()

        if prompt_name not in prompts:
            available_prompts = ", ".join(prompts.keys())
            raise ValueError(
                f"Prompt '{prompt_name}' not found. "
                f"Available prompts: {available_prompts}"
            )

        prompt_template = prompts[prompt_name]

        try:
            return prompt_template.format(**kwargs)
        except KeyError as e:
            raise ValueError(
                f"Missing required parameter {e} for prompt '{prompt_name}'"
            )

    def reload_prompts(self):
        """Force reload prompts from file"""
        self._prompts = None
        self._prompts_mtime = None
        return self.load_prompts()

    def list_prompts(self) -> list:
        """List all available prompt names"""
        prompts = self.load_prompts()
        return list(prompts.keys())
