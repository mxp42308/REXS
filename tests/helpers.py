from datetime import date

from rexs.jev import plan_questions

SAMPLE='''Looking for a studio or one bedroom in Streeterville, Lakeview, or Lincoln Park, with a move in date by October 15. Budget is around $2,000, with flexibility to go higher. Square footage and location are priorities. She wants a spacious room, good kitchen space and counter space, and a larger bathroom with counter space. A building with a gym, common area, workspace, and other amenities would be great, but those are not dealbreakers. An included utility package is not required. Washer and dryer in the building works for her.

She works in Evanston and currently takes the CTA Red Line, then transfers to the Purple Line, which she prefers. Stops before Wilson are of interest. She expects to drive by November, so transit access matters now, but proximity to the lake does not.'''


class FixtureProvider:
    """Only used by tests. No offline inference fallback in the real application."""
    def __init__(self, overrides=None): self.overrides=overrides or {}

    def interpret(self,text,c):
        q=plan_questions(c); answers={}
        for k,spec in q.items():
            if spec['type']=='score':
                a={'type':'score','score':2.,'confidence':.95,'legend':{str(i):s for i,s in enumerate(spec['criteria'])},'probabilities':{'2':1.0}}
            else:
                default='none' if 'none' in spec['criteria'] else ('unclear' if 'unclear' in spec['criteria'] else next(iter(spec['criteria'])))
                a={'type':'choice','choice':default,'confidence':.95,'probabilities':{default:1.0}}
            answers[k]=a
        def select(k,v):
            answers[k]['choice']=v; answers[k]['probabilities']={v:1.0}
        select('budget_flexibility','flexible'); select('budget_basis','unspecified')
        for x in c['money']:
            if x.value==2000: select('budget_target',x.id)
        for x in c['dates']:
            if x.evidence.text=='October 15': select('move_date',x.id)
        select('move_relation','by'); select('laundry','shared_acceptable')
        for x in c['units']: select('unit_'+x.id,'accepted')
        for x in c['locations']: select('location_'+x.id,'desired' if x.value in ['Streeterville','Lakeview','Lincoln Park'] else 'context')
        for x in c['sentences']:
            select(x.id+'_topic','other'); select(x.id+'_priority','preferred')
        for key in ['space','kitchen','bathroom']:
            select(key+'_priority','preferred')
            source=next((x for x in c['sentences'] if 'counter space' in x.evidence.text),None)
            if source: select(key+'_evidence',source.id)
        for key in ['gym','common_area','workspace']:
            select(key+'_priority','optional')
            source=next((x for x in c['sentences'] if 'dealbreakers' in x.evidence.text),None)
            if source: select(key+'_evidence',source.id)
        select('lake_priority','optional')
        source=next((x for x in c['sentences'] if 'lake' in x.evidence.text),None)
        if source: select('lake_evidence',source.id)
        for k,v in self.overrides.items(): answers[k].update(v)
        return answers,'test-fixture-not-live-jev',{'input_tokens':0,'output_tokens':0}
