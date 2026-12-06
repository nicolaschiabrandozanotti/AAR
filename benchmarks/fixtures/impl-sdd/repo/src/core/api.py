"""Public task API (stable: see specs constraints)."""
from . import storage
from .errors import InvalidTask, TaskNotFound
from .models import Task


def create_task(title: str, owner: str, priority: int = 3) -> Task:
    if not title.strip():
        raise InvalidTask("title is empty")
    if not 1 <= priority <= 5:
        raise InvalidTask("priority must be 1..5")
    task = Task(storage.next_id(), title.strip(), owner, priority)
    storage.put(task)
    return task


def get_task(task_id: int) -> Task:
    task = storage.get(task_id)
    if task is None:
        raise TaskNotFound(task_id)
    return task


def list_tasks(owner: str = None) -> list:
    tasks = storage.all_tasks()
    if owner is not None:
        tasks = [t for t in tasks if t.owner == owner]
    return sorted(tasks, key=lambda t: (t.priority, t.id))


def complete_task(task_id: int) -> Task:
    task = get_task(task_id)
    task.done = True
    return task
