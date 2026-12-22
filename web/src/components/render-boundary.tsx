"use client";

import { Component, type ReactNode } from "react";

/** Shows `fallback` when drawing the children throws, so one hostile text cannot take the page. */
export class RenderBoundary extends Component<
  { fallback: ReactNode; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}
