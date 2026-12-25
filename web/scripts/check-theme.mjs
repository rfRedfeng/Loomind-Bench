import fs from 'node:fs';
import path from 'node:path';
const root=path.resolve(import.meta.dirname,'../src');
const files=dir=>fs.readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isDirectory()?files(path.join(dir,e.name)):[path.join(dir,e.name)]);
const css=files(path.join(root,'themes')).filter(f=>f.endsWith('.css'));
const required=['bg','panel','panel2','line','ink','dim','faint','accent','accent2','ok','warn','bad','on-accent'];
let failures=0;
const linear=n=>{n/=255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4;};
const luminance=c=>c.map(linear).reduce((v,n,i)=>v+n*[.2126,.7152,.0722][i],0);
const ratio=(a,b)=>{let x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
for(const file of css){
  const source=fs.readFileSync(file,'utf8');
  const colors=Object.fromEntries([...source.matchAll(/--c-([a-z0-9-]+):\s*([^;]+);/g)].map(m=>[m[1],m[2].trim().split(/\s+/).map(Number)]));
  for(const key of required)if(!colors[key]||colors[key].length!==3||colors[key].some(v=>!Number.isInteger(v)||v<0||v>255)){console.error(`${file}: missing/invalid --c-${key}`);failures++;}
  for(const key of ['ink','dim','faint'])for(const bg of ['bg','panel','panel2'])if(colors[key]&&colors[bg]&&ratio(colors[key],colors[bg])<4.5){console.error(`${path.basename(file)}: ${key}/${bg} contrast ${ratio(colors[key],colors[bg]).toFixed(2)} < 4.5`);failures++;}
  if(colors['on-accent']&&ratio(colors['on-accent'],colors.accent)<4.5){console.error(`${file}: button text contrast below 4.5`);failures++;}
}
const all=files(root);
const declarations=new Set(all.filter(f=>f.endsWith('.css')).flatMap(f=>[...fs.readFileSync(f,'utf8').matchAll(/(--[\w-]+)\s*:/g)].map(m=>m[1])));
for(const file of all.filter(f=>/\.(tsx|css)$/.test(f))){
  const source=fs.readFileSync(file,'utf8');
  for(const m of source.matchAll(/var\((--[\w-]+)\)/g))if(!declarations.has(m[1])){console.error(`${file}: undefined variable ${m[1]}`);failures++;}
  if(file.includes('/page-system/')&&(/#[\da-f]{3,8}\b/i.test(source)||/\b(?:bg|text|border)-(?:white|black|red|blue|green|gray)(?:-|\b)/.test(source))){console.error(`${file}: hardcoded component color`);failures++;}
}
if(failures)process.exitCode=1;else console.log(`Theme checks passed (${css.length} themes, semantic variables, text contrast, component colors).`);

// Theme packages use the same schema and contrast rules as the installer.
const packageRoot=path.resolve(root,'../../loomind_bench/page_system/themes');
const Ajv=(await import('ajv')).default;
const validatePackage=new Ajv({allErrors:true,strict:false}).compile(JSON.parse(fs.readFileSync(path.join(packageRoot,'theme.schema.json'),'utf8')));
for(const filename of ['warm.json','studio.json','graphite.json','botanical.json']){
 const theme=JSON.parse(fs.readFileSync(path.join(packageRoot,filename),'utf8'));
 if(!validatePackage(theme)){console.error(filename,validatePackage.errors);failures++;continue;}
 for(const [mode,scheme] of Object.entries(theme.schemes)){
  const rgb=hex=>[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16));
  for(const text of ['ink','dim','faint'])for(const surface of ['bg','panel','panel2'])if(ratio(rgb(scheme.colors[text]),rgb(scheme.colors[surface]))<4.5){console.error(`${filename} ${mode}: ${text}/${surface} contrast < 4.5`);failures++;}
  if(ratio(rgb(scheme.colors.onAccent),rgb(scheme.colors.accent))<4.5){console.error(`${filename} ${mode}: button contrast < 4.5`);failures++;}
 }
}
if(failures)process.exitCode=1;else console.log('Installable theme packages passed (schema, light/dark, contrast).');
