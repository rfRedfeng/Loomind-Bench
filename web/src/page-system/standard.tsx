import type { ComponentRegistration } from './types';
import DataTable from './standard/Table';
import manifest from '../../../loomind_bench/page_system/component-manifest.json';
import {Metric,Markdown,BarChart,Progress,StatusList,Card} from './standard/Basic';
import List from './standard/List';
import Timeline from './standard/Timeline';
import Calendar from './standard/Calendar';
import Detail from './standard/Detail';
import MasterDetail from './standard/MasterDetail';
import Heatmap from './standard/Heatmap';
import StackedBars from './standard/StackedBars';
import Tiles from './standard/Tiles';
import TaskList from './standard/TaskList';
import ViewRef from './standard/ViewRef';
import RecordTable from './standard/RecordTable';
import KanbanBoard from './standard/KanbanBoard';
import ChartCard from './standard/ChartCard';
export { formatValue } from './standard/format';

const views = {Metric,Markdown,DataTable,BarChart,Progress,StatusList,Card,List,Timeline,Calendar,Detail,MasterDetail,Heatmap,StackedBars,Tiles,TaskList,ViewRef,RecordTable,KanbanBoard,ChartCard};

/** A single capability manifest is shared by the catalogue and backend. */
export const standard: ComponentRegistration[] = manifest.components.map(entry => ({...entry,render:views[entry.id as keyof typeof views]})) as unknown as ComponentRegistration[];
