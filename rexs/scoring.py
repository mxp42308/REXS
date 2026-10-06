"""Score source-backed assessments. Unknowns never become exclusions."""
from .models import ScoreInput


def score_candidate(data: ScoreInput):
    requirements={r.id:r for r in data.criteria.requirements}
    features={f'feature:{f.id}':f for f in data.criteria.features}
    signals={**requirements,**features}
    assessments={a.requirement_id:a for a in data.assessments}
    if len(assessments)!=len(data.assessments): raise ValueError('Duplicate assessment IDs.')
    if set(assessments)-set(signals): raise ValueError('Unknown requirement ID.')
    hard_failures=[]; pending=[]; matched=[]; earned=possible=covered=0.0
    # Features are narrower than mixed source sentences. For scoring, avoid double counting
    # sentences used as evidence for an independently assessed feature.
    feature_evidence={f.evidence.text for f in features.values() if f.evidence is not None}
    for key,r in signals.items():
        a=assessments.get(key)
        supported=a is not None and bool(a.source_ids)
        status=a.status if supported else 'unknown'
        if status in ('unknown','conflicting') or r.needs_review:
            pending.append(key)
        if not r.needs_review and supported:
            if r.priority=='required' and status=='unmet': hard_failures.append(key)
            if r.priority=='avoid' and status=='matched': hard_failures.append(key)
        if r.priority not in ('required','preferred','avoid') or r.needs_review: continue
        if key in requirements and r.evidence.text in feature_evidence: continue
        weight=r.weight if key in requirements else r.importance/3
        possible+=weight
        if status in ('matched','unmet'):
            covered+=weight
            good=(status=='matched' and r.priority!='avoid') or (status=='unmet' and r.priority=='avoid')
            if good: earned+=weight; matched.append(key)
    return {
        'decision':'excluded' if hard_failures else 'agent_review',
        'preference_score':round(100*earned/covered,1) if covered else None,
        'evidence_coverage':round(100*covered/possible,1) if possible else 0,
        'hard_failures':hard_failures,'pending':pending,'matched':matched,
        'notes':['This preference score cannot establish a confirmed match. Price, unit identity, availability, and all hard constraints require handoff validation.','A high score with low evidence coverage is an incomplete lead.'],
    }
