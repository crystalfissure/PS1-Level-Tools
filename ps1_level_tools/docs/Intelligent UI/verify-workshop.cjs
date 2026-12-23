// Read-only content audit. Run: node verify-workshop.cjs
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=process.argv.includes('--root')?path.resolve(process.argv[process.argv.indexOf('--root')+1]):__dirname,context={window:{}};
vm.createContext(context);
const index=fs.readFileSync(path.join(root,'index.html'),'utf8');
const scripts=[...index.matchAll(/<script[^>]+src="([^"]+)"/g)].map(m=>m[1]);
for(const file of scripts.filter(f=>f!=='workshop.js'&&f!=='../theme.js'))vm.runInContext(fs.readFileSync(path.join(root,file),'utf8'),context,{filename:file});
const lessons=context.window.PS1_LESSONS,ids=new Set(lessons.map(l=>l.id));
const toolIds=new Set((context.window.PS1_TOOL_INDEX||[]).map(tool=>'tool-'+tool.id));
const pageIds=new Set([...index.matchAll(/\sid=["']([^"']+)["']/g)].map(match=>match[1]));
const hasWorkshopAnchor=anchor=>pageIds.has(anchor)||ids.has(anchor)||toolIds.has(anchor);
const errors=[],references=new Set();
const escapeAttr=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function check(link,owner,base=root){
 if(!link||/^(https?:|mailto:|data:)/.test(link)||link.includes('${'))return;
 const [file,anchor]=link.split('#');
 if(!file){if(!hasWorkshopAnchor(anchor))errors.push(`${owner}: unknown Workshop anchor #${anchor}`);return;}
 const full=path.resolve(base,decodeURIComponent(file));references.add(full);
 if(!fs.existsSync(full)){errors.push(`${owner}: missing ${link}`);return;}
 if(anchor&&/\.html$/.test(file)){
  if(full===path.join(root,'index.html')){if(!hasWorkshopAnchor(anchor))errors.push(`${owner}: unknown Workshop anchor ${anchor}`);}
  else if(!new RegExp(`id=["']${anchor.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')}["']`).test(fs.readFileSync(full,'utf8')))errors.push(`${owner}: missing anchor ${link}`);
 }
}
function markup(text,owner,base=root){for(const m of text.matchAll(/(?:href|src)=["']([^"']+)["']/g))check(m[1],owner,base);}
if(ids.size!==lessons.length)errors.push('Duplicate lesson IDs');
const grouped=(context.window.PS1_LESSON_GROUPS||[]).flatMap(g=>g[2]);
if(grouped.length!==lessons.length||new Set(grouped).size!==lessons.length||grouped.some(id=>!ids.has(id)))errors.push('Every lesson must appear exactly once in navigation groups');
const manifest=JSON.parse(fs.readFileSync(path.join(root,'lesson-manifest.json'),'utf8'));
if(JSON.stringify(manifest.lessons)!==JSON.stringify(lessons))errors.push('Generated lesson manifest is stale: run tools/build_workshop.cjs');
const reading=fs.readFileSync(path.join(root,'read.html'),'utf8');
if(!index.includes('src="tool-index.js"')||!index.includes('id="tools-az"'))errors.push('Tool index is not wired into Workshop navigation');
for(const tool of context.window.PS1_TOOL_INDEX||[]){
 if(!reading.includes(`data-tool="${tool.id}"`))errors.push(`${tool.id}: reading edition has no card`);
 if(!tool.summary||!tool.where.length)errors.push(`${tool.id}: incomplete card`);
 check(tool.guide,tool.id);
 for(const reference of tool.references||[])check(reference.href,tool.id);
 for(const lesson of tool.taught)if(!ids.has(lesson.id))errors.push(`${tool.id}: unknown lesson ${lesson.id}`);
}
for(const lesson of lessons){
 if(lesson.practice||lesson.file)check(lesson.practice||'../../tutorials/'+lesson.file,lesson.id);
 check('../'+lesson.source,lesson.id);
 if(lesson.image)check('../images/'+lesson.image,lesson.id);
 for(const step of lesson.steps){if(step.length>3){if(step.length!==5||!step[4])errors.push(`${lesson.id}: a step picture needs alt text`);check('../images/'+step[3],lesson.id);}}
 if(lesson.how){if(!lesson.how.text)errors.push(`${lesson.id}: How it works needs text`);markup(lesson.how.text,lesson.id);if(lesson.how.image){check('../images/'+lesson.how.image,lesson.id);if(!lesson.how.alt)errors.push(`${lesson.id}: How it works picture needs alt text`);}}
 for(const [,link] of lesson.checkpoints||[])check(link,lesson.id);
 for(const id of lesson.related||[])if(!ids.has(id))errors.push(`${lesson.id}: unknown related lesson ${id}`);
 for(const value of [lesson.extra||'',lesson.fromScratch||'',...lesson.steps.flat(),...lesson.trouble.flat()])markup(value,lesson.id);
 for(const value of [lesson.start,lesson.lead,lesson.takeaway,lesson.controls,lesson.caption||'',lesson.quiz.q,lesson.quiz.why,...lesson.quiz.options])markup(value,lesson.id);
 if(!reading.includes(`data-lesson="${lesson.id}"`)||lesson.steps.some(step=>step.some((part,index)=>!reading.includes(index===4?escapeAttr(part):part))))errors.push(`${lesson.id}: reading edition does not match the shared steps`);
 if(!Number.isInteger(lesson.quiz.answer)||lesson.quiz.answer<0||lesson.quiz.answer>=lesson.quiz.options.length)errors.push(`${lesson.id}: invalid quiz answer`);
 if(!lesson.preflight||['target','selection','settings','reminder'].some(k=>!lesson.preflight[k]))errors.push(`${lesson.id}: missing input-check guidance`);
 if(!lesson.origin||['sidebar_tab','panel_path','button_label','mode_required','blank_scene_tip'].some(k=>!lesson.origin[k]))errors.push(`${lesson.id}: missing blank-scene sidebar origin`);
 if(lessons.indexOf(lesson)>=8&&!context.window.PS1_MORE_LABS[lesson.lab])errors.push(`${lesson.id}: missing diagram`);
}
for(const route of context.window.PS1_LEARNING_ROUTES||[])for(const id of route.lessons)if(!ids.has(id))errors.push(`Route ${route.title}: unknown lesson ${id}`);
// Draw the selectable teaching states so dynamic image paths are checked too.
// A cached browser must not conceal a missing image in a fresh checkout.
let diagramStates=0;
for(const [id,lab] of Object.entries(context.window.PS1_MORE_LABS||{})){
 const queue=[JSON.parse(JSON.stringify(lab.defaults))],seen=new Set();
 while(queue.length&&seen.size<128){
  const state=queue.shift(),key=JSON.stringify(state);if(seen.has(key))continue;seen.add(key);
  const controls=[];
  const numeric=(values)=>{if(values.some(v=>!Number.isFinite(Number(v))))throw new Error('non-finite drawing coordinate');};
  const h={fmt:n=>Number(n).toLocaleString('en',{maximumFractionDigits:2}),range:(key,label,min,max)=>{controls.push({key,options:[[min],[max]]});return '';},check:(key)=>{controls.push({key,options:[[true],[false]]});return '';},button:()=>'',
   select:(key,label,options)=>{controls.push({key,options});return '';},
   line:(...v)=>{numeric(v.slice(0,4));return '';},circle:(x,y,r=5)=>{numeric([x,y,r]);return '';},
   text:(x,y,text)=>{numeric([x,y]);return String(text);},poly:points=>{points.forEach(p=>numeric(p));return '';},svg:body=>body};
  try{
   lab.controls(state,h);const result=lab.draw(state,h);markup(result.graphic||'',`Diagram ${id}`);diagramStates++;
   for(const c of controls)for(const [value] of c.options){const next=JSON.parse(JSON.stringify(state));next[c.key]=value;if(lab.changed)lab.changed(next,c.key);queue.push(next);}
  }catch(error){errors.push(`Diagram ${id}: ${error.message}`);break;}
 }
}
function htmlFiles(folder){for(const item of fs.readdirSync(folder,{withFileTypes:true})){const full=path.join(folder,item.name);if(item.isDirectory()){if(item.name!=='videos')htmlFiles(full);}else if(item.name.endsWith('.html'))markup(fs.readFileSync(full,'utf8'),path.relative(root,full),folder);}}
htmlFiles(root);
const report={lessons:lessons.length,steps:lessons.reduce((n,l)=>n+l.steps.length,0),diagramStates,localReferences:references.size,errors};
if(process.argv.includes('--write-assets')&&!errors.length){
 const addon=path.resolve(root,'../..');
 fs.writeFileSync(path.join(root,'lesson-assets.json'),JSON.stringify([...references].filter(p=>/\.(blend|png|webp|obj)$/.test(p)).map(p=>path.relative(addon,p).split(path.sep).join('/')).sort(),null,2)+'\n');
}
console.log(JSON.stringify(report,null,2));
process.exitCode=errors.length?1:0;
