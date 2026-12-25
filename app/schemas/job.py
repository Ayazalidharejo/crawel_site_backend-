from typing import Literal

from pydantic import BaseModel


class JobCreate(BaseModel):
    """Choose stored-data analysis, crawling, or a full crawl-and-analysis run."""

    job_type: Literal["crawl", "analysis", "full"] = "full"
