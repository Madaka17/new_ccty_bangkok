import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { Button } from './ui.jsx';

describe('Button', () => {
  it('uses pill corners for every variant', () => {
    for (const variant of ['primary', 'secondary', 'ghost', 'danger']) {
      const out = renderToStaticMarkup(<Button variant={variant}>x</Button>);
      expect(out).toContain('rounded-full');
      expect(out).not.toContain('rounded-md');
    }
  });
});
