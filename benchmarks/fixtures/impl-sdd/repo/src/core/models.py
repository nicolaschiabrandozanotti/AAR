from dataclasses import dataclass


@dataclass
class Task:
    id: int
    title: str
    owner: str
    priority: int = 3
    done: bool = False
