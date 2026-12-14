import { Component, type ReactNode } from 'react';
import { ErrorBox } from '../components/States';
type ComponentBoundaryProps = { children: ReactNode; resetKey: string; dataRef?: unknown };

export default class ComponentBoundary extends Component<ComponentBoundaryProps, { error: string }> {
  state = { error: '' };
  static getDerivedStateFromError(error: Error) { return { error: error.message }; }
  componentDidUpdate(prev: Readonly<ComponentBoundaryProps>) {
    if ((prev.resetKey !== this.props.resetKey || prev.dataRef !== this.props.dataRef) && this.state.error) {
      this.setState({ error: '' });
    }
  }
  render() { return this.state.error ? <ErrorBox message={`组件错误：${this.state.error}`} onRetry={() => this.setState({error:''})} /> : this.props.children; }
}
