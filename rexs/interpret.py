from datetime import datetime
from zoneinfo import ZoneInfo

from .candidates import discover
from .jev import FEATURES, plan_questions, validate_answers
from .locations_align import align_location_records
from .models import Budget, Feature, Location, MoveIn, Requirement, SearchCriteria, UnitOption, Value

# Initial operational threshold, not a claim of measured model accuracy.
REVIEW_THRESHOLD = .70


def interpret(text, provider, today=None):
    now = datetime.now(ZoneInfo('America/Chicago'))
    today = today or now.date()
    c = discover(text,today)
    answers, model, usage = provider.interpret(text,c)
    validate_answers(answers,plan_questions(c))
    notes=[]
    def answer(key): return answers[key]['choice']
    def confidence(key): return answers[key]['confidence']
    def uncertain(key): return confidence(key) < REVIEW_THRESHOLD
    def pick(key, group):
        v = next((x for x in c[group] if x.id == answer(key)),None)
        return Value(value=v.value if v else None, evidence=v.evidence if v else None,confidence=confidence(key),needs_review=v is None or uncertain(key))
    budget=Budget(target=pick('budget_target','money'),maximum=pick('budget_maximum','money'),flexibility=answer('budget_flexibility'),flexibility_needs_review=uncertain('budget_flexibility') or answer('budget_flexibility')=='unspecified',basis=answer('budget_basis'),basis_needs_review=uncertain('budget_basis') or answer('budget_basis')=='unspecified')
    if budget.flexibility=='flexible' and budget.maximum.value is not None:
        budget.maximum.needs_review=True
        notes.append('A flexible budget and a maximum were both detected. Confirm whether the maximum is a real ceiling.')
    if budget.target.value is None: notes.append('No supported rent target found. Original budget wording remains in the notes.')
    if budget.maximum.value is None: notes.append('No hard rent maximum specified. Higher-priced leads must not be automatically excluded.')
    if budget.target.value is not None and budget.maximum.value is not None and budget.target.value > budget.maximum.value:
        budget.target.needs_review=budget.maximum.needs_review=True
        notes.append('The rent target exceeds the detected maximum. Both amounts require review.')
    if budget.basis=='unspecified': notes.append('Budget basis is unspecified. Show base rent, fees, and total cost separately.')
    d=next((x for x in c['dates'] if x.id==answer('move_date')),None)
    move=MoveIn(date=d.value['date'] if d else None,relation=answer('move_relation'),evidence=d.evidence if d else None,confidence=confidence('move_date'),needs_review=not d or uncertain('move_date') or uncertain('move_relation') or answer('move_relation')=='unspecified',year_inferred=d.value['year_inferred'] if d else False)
    if move.year_inferred:
        move.needs_review=True
        notes.append(f'Move-in year inferred as {today.year} from the current local date; confirm the year. No automatic rollover to next year.')
    if not move.date:
        move.needs_review=True
        notes.append('Move-in date could not be normalized. Relative or unusual date wording is preserved for review.')
    elif move.date < today.isoformat():
        move.needs_review=True
        notes.append('The interpreted move-in date is in the past. Confirm the date; no year was silently changed.')
    units=[]
    for x in c['units']:
        k='unit_'+x.id
        # Keep ambiguous options for review, not exclusion.
        if answer(k) in ('accepted','unclear') or uncertain(k):
            units.append(UnitOption(**x.value,evidence=x.evidence,confidence=confidence(k),needs_review=uncertain(k) or answer(k)!='accepted'))
    locations=[]
    for x in c['locations']:
        k='location_'+x.id
        if answer(k)!='context' or uncertain(k):
            locations.append(Location(name=x.value,role=answer(k),evidence=x.evidence,confidence=confidence(k),needs_review=uncertain(k) or answer(k)=='unclear'))
    before_desired={l.name for l in locations if l.role=='desired'}
    locations=align_location_records(locations)
    after_desired={l.name for l in locations if l.role=='desired'}
    if before_desired - after_desired:
        notes.append('Some place mentions could not be matched to your property-network location labels and were kept for review only: '+', '.join(sorted(before_desired-after_desired))+'.')
    if after_desired:
        notes.append('Location focus aligned to property network labels: '+', '.join(sorted(after_desired))+'.')
    requirements=[]
    for x in c['sentences']:
        keys=[x.id+'_priority',x.id+'_topic',x.id+'_importance']
        importance=answers[keys[2]]['score']
        requirements.append(Requirement(id=x.id,description=x.evidence.text,topic=answer(keys[1]),priority=answer(keys[0]),importance=importance,weight=importance/3,confidence=min(confidence(k) for k in keys),evidence=x.evidence,needs_review=any(uncertain(k) for k in keys) or answer(keys[0])=='unclear'))
    features=[]
    for key,desc in FEATURES.items():
        source=next((x for x in c['sentences'] if x.id==answer(key+'_evidence')),None)
        priority=answer(key+'_priority')
        if source is None and priority=='unclear': continue
        conf=min(confidence(key+'_'+suffix) for suffix in ['priority','importance','evidence'])
        features.append(Feature(id=key,description=desc,priority=priority,confidence=conf,importance=answers[key+'_importance']['score'],evidence=source.evidence if source else None,needs_review=conf<REVIEW_THRESHOLD or source is None or priority=='unclear'))
    if any(r.needs_review for r in requirements): notes.append('Some source statements have uncertain or mixed priorities. Retain them during research; do not treat them as hard filters.')
    if not c['units']: notes.append('No unit-type candidates recognized. Do not assume a bedroom count.')
    if not any(l.role=='desired' for l in locations): notes.append('No desired neighborhood was confidently identified. Preserve location wording for research.')
    return SearchCriteria(generated_at=now.isoformat(),reference_date=today,original_blurb=text,provider='typesafe',model=model,budget=budget,move_in=move,unit_options=units,locations=locations,requirements=requirements,features=features,laundry=answer('laundry'),laundry_needs_review=uncertain('laundry') or answer('laundry')=='unspecified',scoring_policy={
        'review_threshold':REVIEW_THRESHOLD,
        'threshold_status':'Initial heuristic; evaluate against real labeled calls before treating as calibrated.',
        'unknown_evidence':'Retain as a pending lead; never translate missing information into unmet.',
        'hard_exclusion':'Requires confident explicit hard requirement and supported evidence of failure.',
        'ranking':'Unit fit is 0-100 after live site reads; 100 is a perfect observed fit to stated constraints.',
        'publication':'This file is search criteria, not a validated apartment handoff or proof of fit.',
        'location_alignment':'Desired locations are mapped onto property-registry neighborhood labels before inventory scan.',
    },review_notes=notes,usage=usage,judgments=answers)
