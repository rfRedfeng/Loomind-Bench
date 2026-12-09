import Ajv from 'ajv';
import schema from '../../../loomind_bench/page_system/themes/theme.schema.json';
import type {ThemePackage} from './types';
const check=new Ajv({allErrors:true,strict:false}).compile(schema);
function luminance(hex:string){return [1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);}
function contrast(a:string,b:string){const x=luminance(a),y=luminance(b);return(Math.max(x,y)+.05)/(Math.min(x,y)+.05);}
export function validateTheme(value:unknown):asserts value is ThemePackage {
 if(!check(value))throw new Error('主题包格式错误：'+(check.errors||[]).map(e=>`${e.instancePath} ${e.message}`).join('；'));
 const theme=value as ThemePackage;
 for(const [name,scheme] of Object.entries(theme.schemes)){
  for(const text of ['ink','dim','faint'] as const)for(const surface of ['bg','panel','panel2'] as const)if(contrast(scheme.colors[text],scheme.colors[surface])<4.5)throw new Error(`${name} 中 ${text}/${surface} 对比度不足 4.5`);
  if(contrast(scheme.colors.onAccent,scheme.colors.accent)<4.5)throw new Error(`${name} 中按钮文字对比度不足 4.5`);
 }
}
