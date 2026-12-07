"""Тақырыптар тек preview емес, PowerPoint нысандарының стилін өзгертеді."""
from contextvars import ContextVar

CURRENT_THEME=ContextVar('presentation_theme',default='academic')
THEMES={
    'swiss':dict(name='Swiss Typography',paper='FAF9F6',ink='171717',accent='C92828',muted='55504B',
                card='EEEAE4',dark='171717',title_size=36,cover_y=1.15,cover_size=46,force_dark=False,
                cover_dark=False,font_heading='Arial',font_body='Arial'),
    'university':dict(name='University Classic',paper='FFF9ED',ink='38232D',accent='7E2944',muted='69545B',
                card='F0E4DC',dark='38232D',title_size=35,cover_y=1.25,cover_size=42,force_dark=False,
                cover_dark=False,font_heading='Times New Roman',font_body='Times New Roman'),
    'academic':dict(name='Modern Academic',paper='FBFAF7',ink='252D2D',accent='24665B',muted='505F5C',
                    card='E7EEEA',dark='19313C',title_size=36,cover_y=1.90,cover_size=49,
                    cover_dark=False,force_dark=False),
    'scientific':dict(name='Scientific Minimal',paper='F8F9FA',ink='242C35',accent='3B597A',muted='526276',
                      card='E8EEF4',dark='17233B',title_size=34,cover_y=1.75,cover_size=47,
                      cover_dark=False,force_dark=False),
    'premium':dict(name='Premium Editorial',paper='FFFFFF',ink='152033',accent='2563EB',muted='64748B',
                   card='F1F5F9',dark='152033',title_size=34,cover_y=1.45,cover_size=44,force_dark=False),
    'dark':dict(name='Dark Research',paper='101C2A',ink='EDF4FF',accent='80D4F0',muted='BDCADB',
                card='203247',dark='101C2A',title_size=35,cover_y=1.35,cover_size=43,force_dark=True),
    'mathematical':dict(name='Mathematical Lecture',paper='FFFDF5',ink='223451',accent='995225',muted='5B626F',
                card='F3ECE0',dark='223451',title_size=36,cover_y=1.05,cover_size=44,force_dark=False,
                cover_dark=False,font_heading='Times New Roman',font_body='Arial'),
    'technology':dict(name='Technology & AI',paper='F2F7FC',ink='132B3C',accent='007D87',muted='435C66',
                card='E3F0F2',dark='102A36',title_size=35,cover_y=1.1,cover_size=45,force_dark=False,
                cover_dark=True,font_heading='Arial',font_body='Arial'),
}


def theme():return THEMES[CURRENT_THEME.get()]


def color(value):
    t=theme()
    mapping={'17233B':t['ink'],'5856D6':t['accent'],'F7F8FC':t['paper'],'59667D':t['muted'],
             'EEF0FA':t['card'],'ECEEF8':t['card'],'EAEAF9':t['card'],'E9EAF8':t['card']}
    if t['force_dark']:
        mapping.update({'26334D':t['card'],'C9D4E5':t['muted'],'CBD5E8':t['muted'],
                        'C2C4FF':t['accent'],'AFAAFF':t['accent']})
    return mapping.get(value,value)
