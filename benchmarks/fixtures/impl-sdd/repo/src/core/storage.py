"""In-memory store."""
_TASKS = {}
_NEXT = [1]


def next_id():
    n = _NEXT[0]
    _NEXT[0] += 1
    return n


def put(task):
    _TASKS[task.id] = task


def get(task_id):
    return _TASKS.get(task_id)


def all_tasks():
    return list(_TASKS.values())


def clear():
    _TASKS.clear()
    _NEXT[0] = 1
