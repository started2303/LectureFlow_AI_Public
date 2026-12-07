"""Measured content geometry; never writes or removes educational assertions."""
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Composition:
    role: str
    columns: int
    body_top: float
    body_height: float
    font_size: int
    reason: str

    def report(self):
        return asdict(self)


def compose(item):
    if item.layout in {'title','references'}:
        return Composition(item.layout,1,3.,3.5,23,'Structural page')
    if item.teaching or item.matrix:
        return Composition('worked_example',2,2.95,3.7,23,'Editable verified mathematical example')
    if item.formula:
        return Composition('formula',1,2.9,3.7,24,'Expression followed by its accepted explanation')
    if item.recap or item.layout=='conclusion':role='conclusion'
    elif item.layout in {'comparison','process','definition'}:role=item.layout
    else:role='explanation'
    count=len(item.bullets)
    # Do not leave an orphan third assertion in half of a four-cell grid.
    columns=2 if count in {2,4} and max(map(len,item.bullets),default=0)<160 else 1
    if role=='process':columns=1
    size=27 if count<=2 else 24
    # Reclaim the unused generic-summary band only when it is actually empty.
    top=2.65 if not item.summary.strip() else 3.05
    return Composition(role,columns,top,6.65-top,size,
        'Balance complete assertions by their measured width; preserve every source and word')


def improve_layout(item):
    result=item.model_copy(deep=True)
    if result.layout in {'auto','example','takeaways'} and not (result.matrix or result.formula or result.teaching):
        result.layout='explanation'
    # Explicit comparisons/processes, verified math and recap roles are retained.
    return result
