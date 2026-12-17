"""Offer a verified morning translation for a new feature review, entirely offline."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from time import time

from cloud_media import held_media, separate_credit
from edition_quality import verify_article
from event_topics import article_id, item_id
from feature_readers import link_only_decisions
from newsroom_network import check_destination
from source_articles import CACHE, extract
from workbench_features import DATA, hyperlink, url_key


def _source_blocks(blocks):
    """Compare every block in order, ignoring only citations and photo storage metadata."""
    def normalize(value):
        if isinstance(value, list):
            return [normalize(row) for row in value]
        if not isinstance(value, dict):
            return value
        result = {k:normalize(v) for k,v in value.items() if k not in ('sources','photo')}
        if 'photo' in value:
            photo = value['photo']
            url = photo.get('imageUrl') or photo.get('url') or photo.get('src')
            if not hyperlink(url) or not url.startswith('https://'):
                raise ValueError('原图链接缺失')
            result['photo'] = url
        return result
    return normalize(blocks)


def _matches(body, original, url):
    path = CACHE / (sha256(url.encode()).hexdigest()+'.html')
    if path.with_suffix('.error.json').exists():
        return False
    if body.get('bodyLanguage')=='original':
        current = body['bodyBlocks']
    elif body.get('readingKind')=='aihot-translation' and body.get('bodyLanguage')=='zh':
        # The upstream Chinese text cannot establish the publisher's original.
        # Only use this workspace's recent, independently collected publisher page.
        if not path.is_file() or not 0 <= time()-path.stat().st_mtime <= 6*3600:
            return False
        current = extract(path.read_bytes(),url)
    else:
        return False
    return (not held_media(current) and not separate_credit(current)
            and _source_blocks(current)==_source_blocks(original))


def reuse_edition_translation(body, record, archive, pages=None):
    """Keep the current AIHOT identity. Any doubt returns the ordinary review path."""
    try:
        detail = body.get('detailUrl')
        sid = item_id(detail)
        url = hyperlink(body.get('originalUrl'))
        if (not sid or detail!=record.get('sourceUrl') or not body.get('bodyBlocks')
                or not url.startswith('https://') or not hyperlink(record.get('originalUrl'))
                or url_key(url)!=url_key(record['originalUrl'])
                or (pages and (pages/(sid+'.zh.json')).exists())):
            return body
        key = article_id(url)
        edition = archive.get(key)
        if (not key.startswith('source-') or not edition or edition.get('id')!=key
                or not edition.get('originalBodyBlocks') or not edition.get('translationByline')
                or edition.get('upstreamTranslation') or body.get('originalBodyBlocks')
                or any(row.get('readerWithdrawn') or row.get('sourceLinkOnly')
                       for row in (body, record, edition, archive.get('aihot-item-'+sid,{})))):
            return body
        origin = edition['originalUrl']
        if url_key(origin)!=url_key(url) or not origin.startswith('https://'):
            return body
        check_destination(origin)
        check_destination(url)
        sections = (body.get('aihotPage') or {}).get('sections',[])
        if (sum(s['kind']=='body' for s in sections)!=1
                or any(s['kind'] in ('quoted-post','gallery') for s in sections)
                or held_media(body) or held_media(edition)
                or separate_credit(body['bodyBlocks'],document=body)
                or separate_credit(edition['bodyBlocks'],document=edition)):
            return body
        # Reapply publication checks including rights, both digests, the closing
        # text, section order, photo placement, author and translation completeness.
        verify_article(dict(id=key,authority={'url':origin},summary=edition['guide'],
                            useEditionReader=True),edition)
        if not _matches(body,edition['originalBodyBlocks'],url):
            return body
        restricted = link_only_decisions(DATA/'workbench')
        if url_key(url) in restricted or url_key(detail) in restricted:
            return body
        result = deepcopy(body)
        for field in ('bodyBlocks','originalBodyBlocks','bodyLanguage','translationByline',
                      'sourceName','byline','licenseName','licenseEvidenceUrl','licenseEvidenceLocator'):
            result[field] = deepcopy(edition[field])
        result.update(editionTranslationSource=key,readingKind='aihot-translation',
                      upstreamOriginalUrl=origin)
        # The live reader prioritizes the body's page section over bodyBlocks.
        for section in result['aihotPage']['sections']:
            if section['kind']=='body':
                section.update(blocks=result['bodyBlocks'],heading='正文 · 正刊核译')
        return result
    except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError):
        return body
