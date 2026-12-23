"use strict";
// Pure search shared by the offline Workshop and its unit tests.
window.PS1_DOC_SEARCH = (() => {
  const NO_MATCH = 'No match. Try a simpler word, or browse Tools A–Z';
  const stop = new Set(['a', 'an', 'and', 'at', 'by', 'for', 'from', 'in', 'of', 'on', 'the', 'to', 'with']);
  const strings = value => typeof value === 'string' ? [value] : Array.isArray(value)
    ? value.flatMap(strings) : value && typeof value === 'object' ? Object.values(value).flatMap(strings) : [];
  const plain = text => String(text || '').replace(/<[^>]*>/g, ' ')
    .replace(/&(?:amp|nbsp|quot|lt|gt|#\d+);/g, ' ').toLocaleLowerCase('en');
  const words = text => plain(text).match(/[\p{L}\p{N}]+/gu) || [];
  const forms = word => {
    const out = new Set([word]);
    if ((word.length > 3 || word === 'uvs') && word.endsWith('s')) out.add(word.slice(0, -1));
    if (word.length > 4 && word.endsWith('es')) out.add(word.slice(0, -2));
    for (const suffix of ['ing', 'ed']) if (word.length > suffix.length + 2 && word.endsWith(suffix)) {
      const root = word.slice(0, -suffix.length);
      out.add(root); out.add(root + 'e');
    }
    return out;
  };
  const alike = (a, b) => [...forms(a)].some(form => forms(b).has(form));
  const oneEdit = (a, b) => {
    if (a.length < 5 || Math.abs(a.length - b.length) > 1) return false;
    let i = 0, j = 0, edits = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue; }
      if (++edits > 1) return false;
      if (a.length >= b.length) i++;
      if (b.length >= a.length) j++;
    }
    return edits + (a.length - i) + (b.length - j) === 1;
  };
  const queryWords = query => words(query).filter(word => !stop.has(word));
  const alternatives = (word, synonyms) => (synonyms || [])
    .filter(group => group.some(phrase => words(phrase).some(part => alike(part, word))))
    .flatMap(group => group.flatMap(words)).filter(part => !alike(part, word));
  const querySpecs = (query, synonyms) => queryWords(query).map(word => ({
    word, forms: forms(word), alternatives: new Set(alternatives(word, synonyms).flatMap(part => [...forms(part)]))
  }));
  const intersects = (a, b) => [...a].some(value => b.has(value));
  const relation = (spec, candidate) => {
    const candidateForms = forms(candidate);
    if (intersects(spec.forms, candidateForms)) return 1;
    if (intersects(spec.alternatives, candidateForms)) return .53;
    if (oneEdit(spec.word, candidate)) return .48;
    return 0;
  };
  const textFor = lesson => plain(['title', 'short', 'mode', 'lead', 'takeaway', 'steps', 'trouble',
    'preflight', 'origin', 'extra', 'how', 'start', 'fromScratch', 'checkpoints', 'controls',
    'caption', 'practiceLabel', 'labTitle', 'labNote', 'keywords', 'quiz']
    .flatMap(key => strings(lesson[key])).join(' '));
  const scoreField = (field, specs, weight) => {
    const {fieldWords, fieldForms} = field;
    return specs.reduce((sum, spec) => {
      if (intersects(spec.forms, fieldForms)) return sum + weight;
      if (intersects(spec.alternatives, fieldForms)) return sum + weight * .53;
      if (spec.word.length >= 5 && [...fieldWords].some(word => oneEdit(spec.word, word))) return sum + weight * .48;
      return sum;
    }, 0);
  };
  // The offline catalog stays fixed while the user types. Tokenize each field once.
  const fields = new WeakMap();
  function indexed(item, key, value) {
    if (!fields.has(item)) fields.set(item, new Map());
    const cache = fields.get(item);
    if (!cache.has(key)) {
      const tokens = words(typeof value === 'function' ? value() : value);
      const fieldWords = new Set(tokens);
      cache.set(key, {phrase: ' ' + tokens.join(' ') + ' ', fieldWords,
        fieldForms: new Set([...fieldWords].flatMap(word => [...forms(word)]))});
    }
    return cache.get(key);
  }
  const tagKey = value => words(value).join('-');
  const tagPattern = /#([\p{L}\p{N}]+(?:[-_][\p{L}\p{N}]+)*)/gu;
  const rank = (items, score) => items.map(item => ({...item, score: score(item)}))
    .filter(item => item.score > 0)
    .sort((a, b) => b.score - a.score || String(a.label || a.short || a.title).localeCompare(String(b.label || b.short || b.title), 'en'));
  function search(query, {lessons = [], tools = [], guides = [], synonyms = []} = {}) {
    const tags = [...query.matchAll(tagPattern)].map(match => tagKey(match[1]));
    const text = query.replace(tagPattern, ' ').trim();
    const specs = querySpecs(text, synonyms);
    if (!specs.length && !tags.length) return {tools: [], lessons: [], guide: [], total: 0, message: NO_MATCH};
    const phrase = words(text).join(' ');
    const tagsOnly = !specs.length;
    function field(item, key, weight, bonus = 0, value = item[key]) {
      const index = indexed(item, key, value);
      const matchesPhrase = key === 'keywords'
        ? (value || []).some(tag => words(tag).join(' ') === phrase)
        : index.phrase.includes(' ' + phrase + ' ') ||
          (specs.length === 1 && phrase === specs[0].word && intersects(specs[0].forms, index.fieldForms));
      return scoreField(index, specs, weight) + (bonus && phrase && matchesPhrase ? bonus : 0);
    }
    const tagged = item => tags.every(tag => (item.keywords || []).some(keyword => tagKey(keyword) === tag));
    const operator = text.toLowerCase().replace(/^bpy\.ops\./, '');
    const toolResults = rank(tools.filter(tagged), tool => tagsOnly ? 1 :
      (operator === tool.id ? 2000 : 0) + field(tool, 'label', 130, 310) +
      field(tool, 'keywords', 65, specs.length > 1 ? 270 : 190) + field(tool, 'summary', 35) + field(tool, 'details', 8) +
      field(tool, 'where', 7) + field(tool, 'needs', 6) + field(tool, 'mode', 7));
    const lessonResults = rank(lessons.filter(tagged), lesson => tagsOnly ? 1 :
      (lesson.id === phrase ? 90 : 0) + field(lesson, 'heading', 85, 160, [lesson.title, lesson.short]) +
      // A complete multiword tag such as "one tile lane" is more specific
      // than a heading that happens to contain "one" and "tile".
      field(lesson, 'keywords', 48, specs.length > 1 ? 180 : 105) + field(lesson, 'lead', 28) +
      field(lesson, 'body', 7, 0, () => textFor(lesson)));
    const guideResults = rank(guides.filter(tagged), guide => tagsOnly ? 1 :
      field(guide, 'title', 60, 100) + field(guide, 'summary', 18) +
      field(guide, 'keywords', 50, 160, guide.keywords || []) + field(guide, 'text', 6, 22, guide.text || ''));
    return {tools: toolResults, lessons: lessonResults, guide: guideResults,
      total: toolResults.length + lessonResults.length + guideResults.length, message: NO_MATCH};
  }
  const escape = text => String(text).replace(/[&<>"']/g, c =>
    ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  function highlight(text, query, synonyms = []) {
    const specs = querySpecs(query, synonyms);
    return String(text || '').replace(/[\p{L}\p{N}]+|[^\p{L}\p{N}]+/gu, part =>
      /[\p{L}\p{N}]/u.test(part) && specs.some(spec => relation(spec, part.toLocaleLowerCase('en')))
        ? '<mark>' + escape(part) + '</mark>' : escape(part));
  }
  return {NO_MATCH, plain, words, tagKey, textFor, search, highlight};
})();
