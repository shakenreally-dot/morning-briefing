"""Bind each daily story to an independently verified source article and its own cited image."""
from functools import lru_cache
from pathlib import Path

from news_photos import source_photo
from workbench_features import atomic_json, read_json, url_key


def primary_article(story, event, article):
    cited = [story.get('primarySourceUrl'), (story.get('authority') or {}).get('url')]
    cited.extend(source.get('url') for source in story.get('sources') or [])
    reports = event.get('reports') or []
    for url in dict.fromkeys(ref for ref in cited if ref):
        key = url_key(url)
        # Prefer the publisher's own verified edition over a syndicated copy of the same work.
        for field in ('sourceUrl','originalUrl'):
            for report in reports:
                candidate = report.get(field)
                if not candidate or url_key(candidate)!=key:
                    continue
                reader = article(report['articleId'])
                if (reader.get('id')==report['articleId'] and reader.get('fullTextStatus')=='complete'
                        and reader.get('bodyBlocks') and not reader.get('readerWithdrawn')
                        and reader.get('originalUrl') and reader.get('sourceName')
                        and reader.get('sourceUrl') and url_key(reader['sourceUrl'])==url_key(report['sourceUrl'])
                        and (not report.get('originalUrl') or url_key(reader['originalUrl'])==url_key(report['originalUrl']))):
                    return reader
    return {}


def project_daily_readers(data: Path, index=None, *, dates=None):
    from feature_readers import SAFE_ID
    desk = data / 'workbench'
    index = index or read_json(desk/'event-index.json',{}) or {}
    @lru_cache(maxsize=64)
    def article(identifier):
        return (read_json(desk/'feature-details'/(identifier+'.json'),{}) or {}) if SAFE_ID.fullmatch(identifier) else {}
    # Different editions retain their own selection. The shared event defaults
    # to the most recent daily edition that actually displayed that story.
    event_choices = {}
    projected_events = {}
    groups = index.get('issues') or {}
    if not groups:
        return
    latest = max(groups)
    for day, group in sorted(index.get('issues',{}).items()):
        if dates is not None and day not in dates:
            continue
        dated_file = desk/'reading'/(day+'-revision.json')
        dated = read_json(dated_file,{}) or {'date':day,'articles':{}}
        # Preserve older editions on their original release. Once an edition
        # adopts dated pointers, subsequent rebuilds continue validating them.
        if day not in (dates or {latest}) and not any('primaryArticleId' in r for r in dated.get('articles',{}).values()):
            continue
        edition = read_json(data/'editorial'/(day+'.json'),{}) or read_json(data/'issues'/(day+'.json'),{}) or {}
        if not edition:
            continue
        section = set(edition.get('frontPageIds') or [])
        original = read_json(desk/'reading'/(day+'.json'),{}) or {}
        changed = False
        for story in edition.get('events',[]):
            sid = story['id']
            is_card = sid in section or (story.get('editionReview') or {}).get('role')=='supplement'
            if not is_card or sid not in group:
                continue
            edition_reader = (dated.get('articles') or {}).get(sid, {})
            # An explicitly dated reader does not change this event's shared publisher reports.
            if story.get('useEditionReader') is True and edition_reader.get('editionLocalBody') is True:
                continue
            tid = group[sid]
            if not SAFE_ID.fullmatch(tid):
                continue
            path = desk/'events'/(tid+'.json')
            if tid not in projected_events:
                projected_events[tid] = read_json(path,{}) or {}
            event = projected_events[tid]
            if event.get('id')!=tid:
                continue
            reports = event.get('reports') or []
            prior = (dated.get('articles') or {}).get(sid) or (original.get('articles') or {}).get(sid) or {}
            for origin in (story.get('primarySourceUrl'),(story.get('authority') or {}).get('url')):
                if not origin or not any(r.get('originalUrl') and url_key(r['originalUrl'])==url_key(origin) for r in reports):
                    continue
                from event_topics import article_id, report
                native = article(article_id(origin))
                approved_link = (
                    prior.get('sourceLinkOnly') is True and native.get('sourceLinkOnly') is True
                    and prior.get('sourceUrl') and url_key(prior['sourceUrl']) == url_key(origin)
                    and native.get('originalUrl') and url_key(native['originalUrl']) == url_key(origin)
                )
                verified_body = native.get('fullTextStatus') == 'complete' and native.get('bodyBlocks')
                if ((verified_body or approved_link)
                        and native.get('sourceUrl') and url_key(native['sourceUrl']) == url_key(origin)
                        and not any(r['articleId'] == native['id'] for r in reports)):
                    reports.append(report(origin,native['sourceName'],native['title'],published=native.get('publishedAt')))
            event['reports'] = reports
            choice = {}
            selected = None
            if prior.get('sourceLinkOnly') is True:
                original_url = prior.get('sourceUrl')
                for report_row in reports:
                    if original_url and url_key(report_row['sourceUrl']) == url_key(original_url):
                        guide = article(report_row['articleId'])
                        if guide.get('sourceLinkOnly') and url_key(guide['originalUrl']) == url_key(original_url):
                            choice['primaryArticleId'] = report_row['articleId']
                            break
            else:
                if day != latest and dates is None and prior.get('primaryArticleId'):
                    existing = article(prior['primaryArticleId'])
                    origin = prior.get('originalUrl') or prior.get('sourceUrl')
                    if (origin and existing.get('id') == prior['primaryArticleId']
                            and existing.get('fullTextStatus') == 'complete' and existing.get('bodyBlocks')
                            and not existing.get('readerWithdrawn') and existing.get('originalUrl')
                            and existing.get('sourceUrl') and existing.get('sourceName')
                            and url_key(existing['originalUrl']) == url_key(origin)):
                        selected = existing
                        if not any(r['articleId'] == existing['id'] for r in reports):
                            reports.append({'id': existing['id'], 'articleId': existing['id'],
                                            'sourceUrl': existing['sourceUrl'], 'originalUrl': existing['originalUrl'],
                                            'sourceName': existing['sourceName'],
                                            'title': existing.get('title') or story['title']})
                selected = selected or primary_article(story,event,article)
                if selected:
                    choice['primaryArticleId'] = selected['id']
            photo = story.get('media')
            if source_photo(story,photo) and (photo.get('editorialValue') or {}).get('placement') in {'small','large'}:
                choice['primaryMedia'] = photo
            rank = (day,sid in section,-(story.get('frontPageRank') or 1000))
            if tid not in event_choices or rank > event_choices[tid][0]:
                event_choices[tid] = (rank,path,event,choice)
            row = {k:v for k,v in prior.items() if k not in {'primaryArticleId','primaryMedia'}}
            row.update(choice)
            if selected and (row.get('fullTextStatus')!='complete' or row.get('bodyBlocks')!=selected['bodyBlocks']
                             or url_key(selected['originalUrl']) != url_key(row.get('originalUrl') or row.get('sourceUrl') or '')):
                # A secondary publisher supplied the actual article. Keep the daily
                # guide attributed separately and replace stale full-text metadata.
                own_page = row.get('aihotPage') if story.get('useEditionReader') else None
                for k in ('byline','translationByline','originalBodyBlocks','aihotPage','licenseName','licenseEvidenceUrl',
                          'licenseEvidenceLocator','fullTextReason','readStatus','detailUrl','upstreamOriginalUrl','bodyProvider'):
                    row.pop(k,None)
                for k in ('bodyBlocks','originalBodyBlocks','aihotPage','byline','translationByline','bodyLanguage',
                          'originalUrl','sourceName','licenseName','licenseEvidenceUrl','licenseEvidenceLocator','readingKind'):
                    if selected.get(k):
                        row[k]=selected[k]
                ref={'url':selected['originalUrl'],'name':selected['sourceName']}
                row.update(sourceUrl=selected['originalUrl'],fullTextStatus='complete',bodyType='licensed',
                           rightsReviewed=True,method='editor-reviewed',
                           paragraphs=[{'text':b['text'],'sources':b.get('sources') or [ref]}
                                       for b in selected['bodyBlocks'] if b.get('text')])
                if own_page:
                    row.update(aihotPage=own_page, bodyProvider='aihot', detailUrl=prior.get('detailUrl'))
                row.setdefault('guide',story.get('summary',''))
                row.setdefault('guideSources',[ref for ref in ({
                    'name':s.get('label') or s.get('name'), 'url':s.get('url')} for s in story.get('sources') or []) if ref['url']])
            if not selected and prior.get('primaryArticleId') and not prior.get('sourceLinkOnly'):
                for k in ('bodyBlocks','originalBodyBlocks','aihotPage','byline','translationByline','licenseEvidenceUrl','licenseEvidenceLocator'):
                    row.pop(k,None)
                row.update(fullTextStatus='unavailable',fullTextReason='本期引用稿的可读全文尚待核实。',bodyType='brief',paragraphs=[])
            if row != prior:
                dated.setdefault('articles',{})[sid] = row
                changed = True
        if changed:
            from daily_reading import write_json
            write_json(dated_file,dated)
    for _,path,event,choice in event_choices.values():
        updated={k:v for k,v in event.items() if k not in {'primaryArticleId','primaryMedia'}}
        updated.update(choice)
        atomic_json(path,updated)

    for tid in set(index.get('features',{}).values()) - event_choices.keys():
        if not tid.startswith('briefing-') or not SAFE_ID.fullmatch(tid):
            continue
        path = desk/'events'/(tid+'.json')
        event = read_json(path,{}) or {}
        if event.get('id')!=tid or not event.get('timeline'):
            continue
        # A reporting timeline may include full liveblogs and background pieces.
        # Only an article cited as evidence for the latest development can lead.
        stages = [step for step in event.get('evidenceTimeline') or []
                  if step.get('kind')=='development' and step.get('url')]
        if stages:
            latest_stage=max(reversed(stages), key=lambda step: step.get('date') or '')
            chosen=primary_article({'primarySourceUrl':latest_stage['url']},event,article)
            if chosen:
                event['primaryArticleId']=chosen['id']
            else:
                event.pop('primaryArticleId',None)
            atomic_json(path,event)
