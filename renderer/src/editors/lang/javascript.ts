import { javascript } from '@codemirror/lang-javascript';
export const load = (o: { jsx?: boolean; typescript?: boolean } = {}) => javascript(o);
