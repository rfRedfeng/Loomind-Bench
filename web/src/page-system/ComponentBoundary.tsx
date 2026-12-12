import { Component, type ReactNode } from 'react';
import { ErrorBox } from '../components/States';
export default class ComponentBoundary extends Component<{children:ReactNode; resetKey:string}, {error:string}> {
  state = {error:''};
  static getDerivedStateFromError(error: Error) { return {error:error.message}; }
  componentDidUpdate(prev: Readonly<{children:ReactNode;resetKey:string}>) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({error:''});
  }
  render() { return this.state.error ? <ErrorBox message={`组件错误：${this.state.error}`} onRetry={() => this.setState({error:''})} /> : this.props.children; }
}
