"""A round that began under an older scheme, which says nothing of a failure: only such a round still asks `gave up`."""
from dataclasses import replace

from vataga.engine import pin


def pin_older(journal, loaded, repository):
    """Pin the round of `journal` to the shipped scheme `task` without its interrupt `step fails` and the wait it leads to."""
    scheme = loaded.scheme(repository, "task")
    older = replace(scheme, nodes={id: node for id, node in scheme.nodes.items() if id != "wait for repair"},
                    edges=tuple(edge for edge in scheme.edges if edge.from_ != "wait for repair"),
                    interrupts=tuple(one for one in scheme.interrupts if one.id != "step fails"))
    assert older != scheme, "the shipped scheme has no interrupt to leave out"
    journal.append({"scheme": pin.pin_record(older)})
