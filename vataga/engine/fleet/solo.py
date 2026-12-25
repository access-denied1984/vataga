"""A machine that runs every task itself."""


class Solo:
    def __init__(self, loaded, state, machine_file):
        pass

    def here(self, reference): return True
    def root_of(self, reference): return None
    def notifies(self): return True
    def runner_problems(self): return {}
    def tick(self, daemon): pass
    def start(self, daemon): pass
    def stop(self): pass
