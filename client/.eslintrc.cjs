// .eslintrc.cjs

module.exports = {
    parser: '@typescript-eslint/parser',
    ignorePatterns: ['.eslintrc.cjs'],
    parserOptions: {
        ecmaVersion: 'latest', // Allows parsing of modern ECMAScript features
        sourceType: 'module', // Allows the use of imports
        ecmaFeatures: {
            jsx: true, // Allows parsing of JSX
        },
        project: './tsconfig.json', // Specifies the TypeScript config file
        tsconfigRootDir: __dirname, // Ensures the parser can find the tsconfig
    },
    overrides: [
        {
            files: ['*.js'],
            excludedFiles: ['**/src/pages/api/*.js'],
            parserOptions: {
                project: null,
            },
        },
    ],
    plugins: [
        '@typescript-eslint',
        'react',
        'react-hooks',
        'jsx-a11y',
        'import',
    ],
    // extends: [
    //   'eslint:recommended',
    //   'plugin:@typescript-eslint/recommended',                  // Uses TypeScript-specific linting rules
    //   'plugin:@typescript-eslint/recommended-requiring-type-checking', // Enforces type-aware linting rules
    //   'plugin:react/recommended',                               // Uses React-specific linting rules
    //   'plugin:react-hooks/recommended',                         // Enforces the Rules of Hooks
    //   'plugin:import/recommended',                              // Import/export syntax checks
    //   'plugin:import/typescript',                               // TypeScript support for import plugin
    //   'next/core-web-vitals',                                   // Next.js specific linting rules
    //   'prettier',                                               // Disables ESLint rules conflicting with Prettier
    // ],
    // rules: {
    //    // General ESLint rules
    //   'no-console': ["warn", { allow: ["warn", "error"] }],
    //   'no-debugger': 'error',
    //   'prefer-const': 'error',

    //   // TypeScript-specific rules
    //   '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_' }], // Warns about unused variables, ignores those starting with _
    //   '@typescript-eslint/explicit-function-return-type': 'off',                  // Disables the need for explicit return types
    //   '@typescript-eslint/no-explicit-any': 'warn',                               // Warns when 'any' is used
    //   '@typescript-eslint/consistent-type-definitions': ['error', 'interface'],
    //   '@typescript-eslint/require-await': [2],
    //   // React-specific rules
    //   'react/prop-types': 'off',                   // Disables prop-types as we use TypeScript
    //   'react/react-in-jsx-scope': 'off',           // Not needed in Next.js
    //   'react/jsx-filename-extension': ['warn', { extensions: ['.jsx', '.tsx'] }], // Enforces file extensions for JSX
    //   'react/jsx-key': 'warn',                     // Warns if 'key' prop is missing in lists

    //   // React Hooks rules
    //   'react-hooks/rules-of-hooks': 'error',       // Checks rules of Hooks
    //   'react-hooks/exhaustive-deps': 'warn',       // Checks effect dependencies

    //   // Import rules
    //   'import/order': [
    //     'warn',
    //     {
    //       'groups': ['builtin', 'external', 'internal', 'parent', 'sibling', 'index', 'object'],
    //       'newlines-between': 'always',
    //       'alphabetize': { order: 'asc', caseInsensitive: true },
    //     },
    //   ],
    //   'import/no-unresolved': 'off',               // Handled by TypeScript
    //   'import/no-extraneous-dependencies': ['error', { devDependencies: true }], // Ensures dependencies are declared
    // },
    settings: {
        'import/resolver': {
            typescript: {
                alwaysTryTypes: true,
            },
        },
        'import/extensions': ['.js', '.jsx', '.ts', '.tsx'],
        react: {
            pragma: 'React',
            version: 'detect',
        },
    },
};
