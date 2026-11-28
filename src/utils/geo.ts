import type { Story, StoryLocation } from '../types/news';

export type MapTheater = 'world' | 'europe' | 'asia-me' | 'americas-africa';

export interface MapCluster {
  key: string;
  location: StoryLocation;
  stories: Story[];
}

interface GazetteerEntry {
  pattern: RegExp;
  location: StoryLocation;
}

/**
 * Tier 1: Specific cities, straits, sub-regions & conference venues.
 * Checked on title first, then used to refine a country match (same ISO), then checked on summary.
 */
const CITY_GAZETTEER: GazetteerEntry[] = [
  {
    pattern: /霍尔木兹海峡|Strait of Hormuz/i,
    location: { name: '霍尔木兹海峡', country: '伊朗', theater: 'asia-me', isoNumeric: '364', lat: 26.57, lon: 56.25 },
  },
  {
    pattern: /海牙|The Hague/i,
    location: { name: '海牙', country: '荷兰', theater: 'europe', isoNumeric: '528', lat: 52.07, lon: 4.30 },
  },
  {
    pattern: /阿萨达巴德|库纳尔省|Asadabad|Kunar/i,
    location: { name: '阿萨达巴德', country: '阿富汗', theater: 'asia-me', isoNumeric: '004', lat: 34.87, lon: 71.15 },
  },
  {
    pattern: /喀布尔|Kabul/i,
    location: { name: '喀布尔', country: '阿富汗', theater: 'asia-me', isoNumeric: '004', lat: 34.53, lon: 69.17 },
  },
  {
    pattern: /亚的斯亚贝巴|Addis Ababa/i,
    location: { name: '亚的斯亚贝巴', country: '埃塞俄比亚', theater: 'americas-africa', isoNumeric: '231', lat: 9.03, lon: 38.76 },
  },
  {
    pattern: /伊斯坦布尔|Istanbul/i,
    location: { name: '伊斯坦布尔', country: '土耳其', theater: 'europe', isoNumeric: '792', lat: 41.01, lon: 28.98 },
  },
  {
    pattern: /安卡拉|Ankara/i,
    location: { name: '安卡拉', country: '土耳其', theater: 'europe', isoNumeric: '792', lat: 39.93, lon: 32.86 },
  },
  {
    pattern: /丹佛|科罗拉多|Denver|Colorado/i,
    location: { name: '丹佛', country: '美国', theater: 'americas-africa', isoNumeric: '840', lat: 39.74, lon: -104.99 },
  },
  {
    pattern: /布鲁塞尔|Brussels/i,
    location: { name: '布鲁塞尔', country: '欧盟', theater: 'europe', isoNumeric: '056', lat: 50.85, lon: 4.35 },
  },
  {
    pattern: /华盛顿|白宫|五角大楼|国会山|特朗普|拜登|Washington/i,
    location: { name: '华盛顿', country: '美国', theater: 'americas-africa', isoNumeric: '840', lat: 38.91, lon: -77.04 },
  },
  {
    pattern: /纽约|联合国总部|New York/i,
    location: { name: '纽约', country: '美国', theater: 'americas-africa', isoNumeric: '840', lat: 40.71, lon: -74.01 },
  },
  {
    pattern: /加沙|Gaza/i,
    location: { name: '加沙', country: '巴勒斯坦', theater: 'asia-me', isoNumeric: '275', lat: 31.50, lon: 34.47 },
  },
  {
    pattern: /耶路撒冷|特拉维夫|Jerusalem|Tel Aviv/i,
    location: { name: '耶路撒冷', country: '以色列', theater: 'asia-me', isoNumeric: '376', lat: 31.77, lon: 35.21 },
  },
  {
    pattern: /日内瓦|Geneva/i,
    location: { name: '日内瓦', country: '瑞士', theater: 'europe', isoNumeric: '756', lat: 46.20, lon: 6.14 },
  },
  {
    pattern: /斯特拉斯堡|Strasbourg/i,
    location: { name: '斯特拉斯堡', country: '法国', theater: 'europe', isoNumeric: '250', lat: 48.57, lon: 7.75 },
  },
  {
    pattern: /巴黎|Paris/i,
    location: { name: '巴黎', country: '法国', theater: 'europe', isoNumeric: '250', lat: 48.86, lon: 2.35 },
  },
  {
    pattern: /伦敦|London/i,
    location: { name: '伦敦', country: '英国', theater: 'europe', isoNumeric: '826', lat: 51.51, lon: -0.13 },
  },
  {
    pattern: /柏林|Berlin/i,
    location: { name: '柏林', country: '德国', theater: 'europe', isoNumeric: '276', lat: 52.52, lon: 13.40 },
  },
  {
    pattern: /马德里|巴塞罗那|加泰罗尼亚|Madrid|Barcelona/i,
    location: { name: '马德里', country: '西班牙', theater: 'europe', isoNumeric: '724', lat: 40.42, lon: -3.70 },
  },
  {
    pattern: /罗马(?!规约|尼亚)|Rome/i,
    location: { name: '罗马', country: '意大利', theater: 'europe', isoNumeric: '380', lat: 41.90, lon: 12.50 },
  },
  {
    pattern: /基辅(?!独立报)|Kyiv/i,
    location: { name: '基辅', country: '乌克兰', theater: 'europe', isoNumeric: '804', lat: 50.45, lon: 30.52 },
  },
  {
    pattern: /莫斯科|克里姆林宫|Moscow/i,
    location: { name: '莫斯科', country: '俄罗斯', theater: 'europe', isoNumeric: '643', lat: 55.76, lon: 37.62 },
  },
  {
    pattern: /德黑兰|Tehran/i,
    location: { name: '德黑兰', country: '伊朗', theater: 'asia-me', isoNumeric: '364', lat: 35.69, lon: 51.39 },
  },
  {
    pattern: /利雅得|Riyadh/i,
    location: { name: '利雅得', country: '沙特阿拉伯', theater: 'asia-me', isoNumeric: '682', lat: 24.71, lon: 46.68 },
  },
  {
    pattern: /贝鲁特|Beirut/i,
    location: { name: '贝鲁特', country: '黎巴嫩', theater: 'asia-me', isoNumeric: '422', lat: 33.89, lon: 35.50 },
  },
  {
    pattern: /大马士革|Damascus/i,
    location: { name: '大马士革', country: '叙利亚', theater: 'asia-me', isoNumeric: '760', lat: 33.51, lon: 36.29 },
  },
  {
    pattern: /巴格达|Baghdad/i,
    location: { name: '巴格达', country: '伊拉克', theater: 'asia-me', isoNumeric: '368', lat: 33.31, lon: 44.37 },
  },
  {
    pattern: /开罗|Cairo/i,
    location: { name: '开罗', country: '埃及', theater: 'americas-africa', isoNumeric: '818', lat: 30.04, lon: 31.24 },
  },
  {
    pattern: /东京|Tokyo/i,
    location: { name: '东京', country: '日本', theater: 'asia-me', isoNumeric: '392', lat: 35.69, lon: 139.69 },
  },
  {
    pattern: /首尔|Seoul/i,
    location: { name: '首尔', country: '韩国', theater: 'asia-me', isoNumeric: '410', lat: 37.57, lon: 126.98 },
  },
  {
    pattern: /平壤|Pyongyang/i,
    location: { name: '平壤', country: '朝鲜', theater: 'asia-me', isoNumeric: '408', lat: 39.04, lon: 125.76 },
  },
  {
    pattern: /新德里|New Delhi/i,
    location: { name: '新德里', country: '印度', theater: 'asia-me', isoNumeric: '356', lat: 28.61, lon: 77.21 },
  },
  {
    pattern: /伊斯兰堡|Islamabad/i,
    location: { name: '伊斯兰堡', country: '巴基斯坦', theater: 'asia-me', isoNumeric: '586', lat: 33.68, lon: 73.05 },
  },
];

/**
 * Tier 2: Specific countries (capital coordinates & ISO 3166-1 numeric codes).
 * When multiple countries appear in one headline, the earliest occurrence in the text wins.
 */
const COUNTRY_GAZETTEER: GazetteerEntry[] = [
  { pattern: /塔吉克斯坦|Tajikistan/i, location: { name: '杜尚别', country: '塔吉克斯坦', theater: 'asia-me', isoNumeric: '762', lat: 38.56, lon: 68.77 } },
  { pattern: /阿富汗|Afghanistan/i, location: { name: '喀布尔', country: '阿富汗', theater: 'asia-me', isoNumeric: '004', lat: 34.53, lon: 69.17 } },
  { pattern: /伊朗|Iran/i, location: { name: '德黑兰', country: '伊朗', theater: 'asia-me', isoNumeric: '364', lat: 35.69, lon: 51.39 } },
  { pattern: /西班牙|Spain/i, location: { name: '马德里', country: '西班牙', theater: 'europe', isoNumeric: '724', lat: 40.42, lon: -3.70 } },
  { pattern: /罗马尼亚|Romania/i, location: { name: '布加勒斯特', country: '罗马尼亚', theater: 'europe', isoNumeric: '642', lat: 44.43, lon: 26.10 } },
  { pattern: /埃塞俄比亚|Ethiopia/i, location: { name: '亚的斯亚贝巴', country: '埃塞俄比亚', theater: 'americas-africa', isoNumeric: '231', lat: 9.03, lon: 38.76 } },
  { pattern: /尼泊尔|Nepal/i, location: { name: '加德满都', country: '尼泊尔', theater: 'asia-me', isoNumeric: '524', lat: 27.72, lon: 85.32 } },
  { pattern: /新加坡|Singapore/i, location: { name: '新加坡', country: '新加坡', theater: 'asia-me', isoNumeric: '702', lat: 1.35, lon: 103.82 } },
  { pattern: /巴西|Brazil/i, location: { name: '巴西利亚', country: '巴西', theater: 'americas-africa', isoNumeric: '076', lat: -15.79, lon: -47.88 } },
  { pattern: /英国|不列颠|United Kingdom|Britain/i, location: { name: '伦敦', country: '英国', theater: 'europe', isoNumeric: '826', lat: 51.51, lon: -0.13 } },
  { pattern: /土耳其|Turkey|Türkiye/i, location: { name: '安卡拉', country: '土耳其', theater: 'europe', isoNumeric: '792', lat: 39.93, lon: 32.86 } },
  { pattern: /也门|胡塞|Yemen/i, location: { name: '萨那', country: '也门', theater: 'asia-me', isoNumeric: '887', lat: 15.37, lon: 44.21 } },
  { pattern: /丹麦|Denmark/i, location: { name: '哥本哈根', country: '丹麦', theater: 'europe', isoNumeric: '208', lat: 55.68, lon: 12.57 } },
  { pattern: /荷兰|Netherlands/i, location: { name: '海牙', country: '荷兰', theater: 'europe', isoNumeric: '528', lat: 52.07, lon: 4.30 } },
  { pattern: /美国|United States|\bU\.?S\.?\b/i, location: { name: '华盛顿', country: '美国', theater: 'americas-africa', isoNumeric: '840', lat: 38.91, lon: -77.04 } },
  { pattern: /乌克兰|Ukraine/i, location: { name: '基辅', country: '乌克兰', theater: 'europe', isoNumeric: '804', lat: 50.45, lon: 30.52 } },
  { pattern: /俄罗斯|Russia/i, location: { name: '莫斯科', country: '俄罗斯', theater: 'europe', isoNumeric: '643', lat: 55.76, lon: 37.62 } },
  { pattern: /以色列|Israel/i, location: { name: '耶路撒冷', country: '以色列', theater: 'asia-me', isoNumeric: '376', lat: 31.77, lon: 35.21 } },
  { pattern: /巴勒斯坦|Palestine/i, location: { name: '加沙', country: '巴勒斯坦', theater: 'asia-me', isoNumeric: '275', lat: 31.50, lon: 34.47 } },
  { pattern: /黎巴嫩|Lebanon/i, location: { name: '贝鲁特', country: '黎巴嫩', theater: 'asia-me', isoNumeric: '422', lat: 33.89, lon: 35.50 } },
  { pattern: /叙利亚|Syria/i, location: { name: '大马士革', country: '叙利亚', theater: 'asia-me', isoNumeric: '760', lat: 33.51, lon: 36.29 } },
  { pattern: /沙特|Saudi/i, location: { name: '利雅得', country: '沙特阿拉伯', theater: 'asia-me', isoNumeric: '682', lat: 24.71, lon: 46.68 } },
  { pattern: /阿联酋|UAE/i, location: { name: '阿布扎比', country: '阿联酋', theater: 'asia-me', isoNumeric: '784', lat: 24.45, lon: 54.38 } },
  { pattern: /卡塔尔|Qatar/i, location: { name: '多哈', country: '卡塔尔', theater: 'asia-me', isoNumeric: '634', lat: 25.29, lon: 51.53 } },
  { pattern: /科威特|Kuwait/i, location: { name: '科威特城', country: '科威特', theater: 'asia-me', isoNumeric: '414', lat: 29.38, lon: 47.98 } },
  { pattern: /伊拉克|Iraq/i, location: { name: '巴格达', country: '伊拉克', theater: 'asia-me', isoNumeric: '368', lat: 33.31, lon: 44.37 } },
  { pattern: /埃及|Egypt/i, location: { name: '开罗', country: '埃及', theater: 'americas-africa', isoNumeric: '818', lat: 30.04, lon: 31.24 } },
  { pattern: /南非|South Africa/i, location: { name: '比勒陀利亚', country: '南非', theater: 'americas-africa', isoNumeric: '710', lat: -25.75, lon: 28.23 } },
  { pattern: /苏丹|Sudan/i, location: { name: '喀土穆', country: '苏丹', theater: 'americas-africa', isoNumeric: '729', lat: 15.50, lon: 32.56 } },
  { pattern: /法国|France/i, location: { name: '巴黎', country: '法国', theater: 'europe', isoNumeric: '250', lat: 48.86, lon: 2.35 } },
  { pattern: /德国|Germany/i, location: { name: '柏林', country: '德国', theater: 'europe', isoNumeric: '276', lat: 52.52, lon: 13.40 } },
  { pattern: /意大利|Italy/i, location: { name: '罗马', country: '意大利', theater: 'europe', isoNumeric: '380', lat: 41.90, lon: 12.50 } },
  { pattern: /波兰|Poland/i, location: { name: '华沙', country: '波兰', theater: 'europe', isoNumeric: '616', lat: 52.23, lon: 21.01 } },
  { pattern: /瑞典|Sweden/i, location: { name: '斯德哥尔摩', country: '瑞典', theater: 'europe', isoNumeric: '752', lat: 59.33, lon: 18.07 } },
  { pattern: /挪威|Norway/i, location: { name: '奥斯陆', country: '挪威', theater: 'europe', isoNumeric: '578', lat: 59.91, lon: 10.75 } },
  { pattern: /芬兰|Finland/i, location: { name: '赫尔辛基', country: '芬兰', theater: 'europe', isoNumeric: '246', lat: 60.17, lon: 24.94 } },
  { pattern: /比利时|Belgium/i, location: { name: '布鲁塞尔', country: '比利时', theater: 'europe', isoNumeric: '056', lat: 50.85, lon: 4.35 } },
  { pattern: /瑞士|Switzerland/i, location: { name: '伯尔尼', country: '瑞士', theater: 'europe', isoNumeric: '756', lat: 46.95, lon: 7.45 } },
  { pattern: /匈牙利|Hungary/i, location: { name: '布达佩斯', country: '匈牙利', theater: 'europe', isoNumeric: '348', lat: 47.50, lon: 19.04 } },
  { pattern: /希腊|Greece/i, location: { name: '雅典', country: '希腊', theater: 'europe', isoNumeric: '300', lat: 37.98, lon: 23.73 } },
  { pattern: /葡萄牙|Portugal/i, location: { name: '里斯本', country: '葡萄牙', theater: 'europe', isoNumeric: '620', lat: 38.72, lon: -9.14 } },
  { pattern: /塞尔维亚|Serbia/i, location: { name: '贝尔格莱德', country: '塞尔维亚', theater: 'europe', isoNumeric: '688', lat: 44.79, lon: 20.45 } },
  { pattern: /日本|Japan/i, location: { name: '东京', country: '日本', theater: 'asia-me', isoNumeric: '392', lat: 35.69, lon: 139.69 } },
  { pattern: /韩国|South Korea/i, location: { name: '首尔', country: '韩国', theater: 'asia-me', isoNumeric: '410', lat: 37.57, lon: 126.98 } },
  { pattern: /朝鲜|North Korea/i, location: { name: '平壤', country: '朝鲜', theater: 'asia-me', isoNumeric: '408', lat: 39.04, lon: 125.76 } },
  { pattern: /印度(?!尼西亚)|India/i, location: { name: '新德里', country: '印度', theater: 'asia-me', isoNumeric: '356', lat: 28.61, lon: 77.21 } },
  { pattern: /巴基斯坦|Pakistan/i, location: { name: '伊斯兰堡', country: '巴基斯坦', theater: 'asia-me', isoNumeric: '586', lat: 33.68, lon: 73.05 } },
  { pattern: /缅甸|Myanmar/i, location: { name: '内比都', country: '缅甸', theater: 'asia-me', isoNumeric: '104', lat: 19.76, lon: 96.07 } },
  { pattern: /泰国|Thailand/i, location: { name: '曼谷', country: '泰国', theater: 'asia-me', isoNumeric: '764', lat: 13.76, lon: 100.50 } },
  { pattern: /越南|Vietnam/i, location: { name: '河内', country: '越南', theater: 'asia-me', isoNumeric: '704', lat: 21.03, lon: 105.85 } },
  { pattern: /菲律宾|Philippines/i, location: { name: '马尼拉', country: '菲律宾', theater: 'asia-me', isoNumeric: '608', lat: 14.60, lon: 120.98 } },
  { pattern: /印尼|印度尼西亚|Indonesia/i, location: { name: '雅加达', country: '印度尼西亚', theater: 'asia-me', isoNumeric: '360', lat: -6.21, lon: 106.85 } },
  { pattern: /马来西亚|Malaysia/i, location: { name: '吉隆坡', country: '马来西亚', theater: 'asia-me', isoNumeric: '458', lat: 3.14, lon: 101.69 } },
  { pattern: /澳大利亚|澳洲|Australia/i, location: { name: '堪培拉', country: '澳大利亚', theater: 'asia-me', isoNumeric: '036', lat: -35.28, lon: 149.13 } },
  { pattern: /新西兰|New Zealand/i, location: { name: '惠灵顿', country: '新西兰', theater: 'asia-me', isoNumeric: '554', lat: -41.29, lon: 174.78 } },
  { pattern: /加拿大|Canada/i, location: { name: '渥太华', country: '加拿大', theater: 'americas-africa', isoNumeric: '124', lat: 45.42, lon: -75.70 } },
  { pattern: /墨西哥|Mexico/i, location: { name: '墨西哥城', country: '墨西哥', theater: 'americas-africa', isoNumeric: '484', lat: 19.43, lon: -99.13 } },
  { pattern: /阿根廷|Argentina/i, location: { name: '布宜诺斯艾利斯', country: '阿根廷', theater: 'americas-africa', isoNumeric: '032', lat: -34.60, lon: -58.38 } },
  { pattern: /委内瑞拉|Venezuela/i, location: { name: '加拉加斯', country: '委内瑞拉', theater: 'americas-africa', isoNumeric: '862', lat: 10.48, lon: -66.90 } },
  { pattern: /智利|Chile/i, location: { name: '圣地亚哥', country: '智利', theater: 'americas-africa', isoNumeric: '152', lat: -33.45, lon: -70.67 } },
  { pattern: /哥伦比亚|Colombia/i, location: { name: '波哥大', country: '哥伦比亚', theater: 'americas-africa', isoNumeric: '170', lat: 4.71, lon: -74.07 } },
  { pattern: /哈萨克斯坦|Kazakhstan/i, location: { name: '阿斯塔纳', country: '哈萨克斯坦', theater: 'asia-me', isoNumeric: '398', lat: 51.16, lon: 71.47 } },
  { pattern: /格鲁吉亚|Georgia/i, location: { name: '第比利斯', country: '格鲁吉亚', theater: 'europe', isoNumeric: '268', lat: 41.72, lon: 44.83 } },
  { pattern: /白俄罗斯|Belarus/i, location: { name: '明斯克', country: '白俄罗斯', theater: 'europe', isoNumeric: '112', lat: 53.90, lon: 27.57 } },
];

/**
 * Tier 3: Supra-national institutions (checked on title before summary countries so EU Council
 * announcements stay pinned to Brussels rather than jumping to overseas territories mentioned inside).
 */
const INSTITUTION_GAZETTEER: GazetteerEntry[] = [
  {
    pattern: /欧盟|欧洲理事会|欧盟委员会|北约|European Council|European Union|NATO/i,
    location: { name: '布鲁塞尔', country: '欧盟', theater: 'europe', isoNumeric: '056', lat: 50.85, lon: 4.35 },
  },
  {
    pattern: /联合国|安理会|United Nations/i,
    location: { name: '纽约', country: '联合国', theater: 'americas-africa', isoNumeric: '840', lat: 40.71, lon: -74.01 },
  },
  {
    pattern: /世贸组织|世卫组织|\bWTO\b|\bWHO\b/i,
    location: { name: '日内瓦', country: '瑞士', theater: 'europe', isoNumeric: '756', lat: 46.20, lon: 6.14 },
  },
];

const BEIJING_LOCATION: StoryLocation = {
  name: '北京',
  country: '中国',
  theater: 'asia-me',
  isoNumeric: '156',
  lat: 39.90,
  lon: 116.40,
};

function findEarliestMatch(text: string, entries: GazetteerEntry[]): StoryLocation | null {
  let bestIndex = Number.POSITIVE_INFINITY;
  let bestLoc: StoryLocation | null = null;
  for (const entry of entries) {
    const m = entry.pattern.exec(text);
    if (m && m.index < bestIndex) {
      bestIndex = m.index;
      bestLoc = entry.location;
    }
  }
  return bestLoc;
}

export function inferTheater(lon: number, lat: number): StoryLocation['theater'] {
  if (lon >= -15 && lon <= 45 && lat >= 34 && lat <= 72) return 'europe';
  if (lon > 32 && lon <= 180) return 'asia-me';
  return 'americas-africa';
}

/**
 * Resolves a geographic anchor for any C1 world-politics story:
 *   1. Uses explicit structured `story.location` (from daily_pipeline.py LLM extraction) when valid.
 *   2. Otherwise applies headline-first multi-tier matching with same-country city refinement.
 */
export function resolveStoryLocation(story: Story): StoryLocation {
  if (
    story.location &&
    typeof story.location.lat === 'number' &&
    typeof story.location.lon === 'number' &&
    Number.isFinite(story.location.lat) &&
    Number.isFinite(story.location.lon) &&
    story.location.name
  ) {
    return {
      ...story.location,
      theater: story.location.theater || inferTheater(story.location.lon, story.location.lat),
    };
  }

  const title = story.title || '';
  const summary = story.summary || '';

  // Step A: Regular Chinese MFA press briefing in Beijing
  if (/外交部发言人.*例行记者会|例行记者会/.test(title)) {
    return BEIJING_LOCATION;
  }

  // Step B: Specific city / strait / sub-region named directly in the headline
  const titleCity = findEarliestMatch(title, CITY_GAZETTEER);
  if (titleCity) return titleCity;

  // Step C: Specific country named in the headline (earliest occurrence wins)
  const titleCountry = findEarliestMatch(title, COUNTRY_GAZETTEER);
  if (titleCountry) {
    // Refine to a more exact city in the same country if the summary names one (e.g. 美国 -> 丹佛)
    const summaryCity = findEarliestMatch(summary, CITY_GAZETTEER);
    if (summaryCity && summaryCity.isoNumeric && summaryCity.isoNumeric === titleCountry.isoNumeric) {
      return summaryCity;
    }
    return titleCountry;
  }

  // Step D: Specific venue/city named in the summary (e.g. "中方在荷兰海牙举办边会")
  const summaryCity = findEarliestMatch(summary, CITY_GAZETTEER);
  if (summaryCity) return summaryCity;

  // Step E: Supra-national institution named in the headline (EU Council -> Brussels)
  const titleInst = findEarliestMatch(title, INSTITUTION_GAZETTEER);
  if (titleInst) return titleInst;

  // Step F: Specific country named in the summary (e.g. "支持尼方" -> 尼泊尔)
  const summaryCountry = findEarliestMatch(summary, COUNTRY_GAZETTEER);
  if (summaryCountry) return summaryCountry;

  // Step G: Supra-national institution in summary or China/domestic fallback
  const summaryInst = findEarliestMatch(summary, INSTITUTION_GAZETTEER);
  if (summaryInst) return summaryInst;

  if (story.region === '国内' || /中国|中方|北京|外交部|国务院/.test(`${title} ${summary}`)) {
    return BEIJING_LOCATION;
  }

  return {
    name: '国际综合',
    country: '全球',
    theater: 'europe',
    lat: 28,
    lon: 18,
  };
}

/**
 * Group stories that map to the same city/location into a single interactive pin.
 */
export function clusterStoriesByLocation(stories: Story[]): MapCluster[] {
  const map = new Map<string, MapCluster>();
  for (const story of stories) {
    const loc = resolveStoryLocation(story);
    const key = `${loc.name}|${loc.country}`;
    const existing = map.get(key);
    if (existing) {
      existing.stories.push(story);
    } else {
      map.set(key, { key, location: loc, stories: [story] });
    }
  }
  // Sort so lead features (non-briefOnly) appear first, then by story count descending
  return [...map.values()].sort((a, b) => {
    const aHasFeature = a.stories.some((s) => !s.briefOnly) ? 1 : 0;
    const bHasFeature = b.stories.some((s) => !s.briefOnly) ? 1 : 0;
    if (bHasFeature !== aHasFeature) return bHasFeature - aHasFeature;
    if (b.stories.length !== a.stories.length) return b.stories.length - a.stories.length;
    return a.location.lon - b.location.lon;
  });
}

export function formatCoordinates(lat: number, lon: number): string {
  const latStr = `${Math.abs(lat).toFixed(2)}°${lat >= 0 ? 'N' : 'S'}`;
  const lonStr = `${Math.abs(lon).toFixed(2)}°${lon >= 0 ? 'E' : 'W'}`;
  return `${latStr} · ${lonStr}`;
}
