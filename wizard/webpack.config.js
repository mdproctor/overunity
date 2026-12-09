import HtmlWebpackPlugin from 'html-webpack-plugin';
import path from 'path';
import { fileURLToPath } from 'url';
import { scanExtensions } from './src/build/schema-composer.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export default {
  context: __dirname,
  entry: './src/main.ts',
  output: {
    path: path.resolve(__dirname, 'dist'),
    filename: 'bundle.js',
    clean: true,
  },
  resolve: {
    extensions: ['.ts', '.js'],
    extensionAlias: {
      '.js': ['.ts', '.js'],
    },
  },
  module: {
    rules: [
      { test: /\.ts$/, use: 'ts-loader', exclude: /node_modules/ },
    ],
  },
  plugins: [
    new HtmlWebpackPlugin({ template: './src/index.html' }),
    {
      apply(compiler) {
        compiler.hooks.emit.tapAsync('ExtensionManifestPlugin', (compilation, callback) => {
          const scriptsRoot = path.resolve(__dirname, '../scripts');
          const baseBuildSchema = path.resolve(__dirname, 'src/build/base-build-schema.json');
          const manifest = scanExtensions(scriptsRoot, baseBuildSchema);
          const json = JSON.stringify(manifest, null, 2);
          compilation.assets['extensions-manifest.json'] = {
            source: () => json,
            size: () => json.length,
          };
          callback();
        });
      },
    },
  ],
  devServer: {
    port: 8080,
    hot: true,
  },
};
