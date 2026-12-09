export type ThemeMode='system'|'light'|'dark';
export type ThemeColors=Record<'bg'|'panel'|'panel2'|'line'|'ink'|'dim'|'faint'|'accent'|'accent2'|'onAccent'|'ok'|'warn'|'bad',string>;
export type ThemeScheme={colors:ThemeColors;typography?:{font?:'system'|'serif'|'mono';scale?:number};shape?:{radius?:number};effects?:{shadow?:'none'|'subtle'|'raised'};background?:{type:'solid'|'gradient'|'image';colors?:string[];angle?:number;url?:string}};
export type ThemePackage={formatVersion:1;id:string;name:string;description?:string;version:string;author?:string;schemes:{light?:ThemeScheme;dark?:ThemeScheme}};
export type Appearance={version:2;active:string;mode:ThemeMode;packages:ThemePackage[];revision:string};
