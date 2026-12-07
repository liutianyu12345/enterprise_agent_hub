module.exports = {
  content: ['./index.html', './src/**/*.{ts,tsx,js}'],
  theme: {
    extend: {
      colors: {
        background: '#fff',
        foreground: '#22243a',
        input: '#e0e2ed',
        ring: '#5d57d5',
        primary: { DEFAULT: '#514cc4', foreground: '#fff' },
        secondary: { DEFAULT: '#f0eefb', foreground: '#413b99' },
        accent: { DEFAULT: '#f2efff', foreground: '#413b99' },
        destructive: { DEFAULT: '#bf384b', foreground: '#fff' },
      },
    },
  },
}
