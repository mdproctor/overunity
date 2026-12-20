#!/usr/bin/env node
'use strict';

const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

const SCRIPTS_DIR = path.join(__dirname, '..', 'scripts');
const VERSION = require('../package.json').version;

const [,, command, ...args] = process.argv;

function run(script, scriptArgs = []) {
    const child = spawn('bash', [path.join(SCRIPTS_DIR, script), ...scriptArgs], {
        stdio: 'inherit',
        cwd: process.cwd(),
    });
    child.on('exit', (code) => process.exit(code ?? 0));
    child.on('error', (err) => {
        if (err.code === 'ENOENT') {
            console.error('Error: bash not found. overunity requires bash (macOS/Linux).');
        } else {
            console.error(`Error: ${err.message}`);
        }
        process.exit(1);
    });
}

function checkPython() {
    try {
        require('child_process').execSync('python3 --version', { stdio: 'ignore' });
    } catch {
        console.error('Error: python3 not found. overunity requires Python 3.');
        process.exit(1);
    }
}

switch (command) {
    case 'setup':
        checkPython();
        run('setup.sh');
        break;

    case 'verify-storage': {
        const url = args[0];
        if (!url) {
            console.error('Usage: npx overunity verify-storage <worker-url>');
            process.exit(1);
        }
        run('verify-storage.sh', [url]);
        break;
    }

    case '--version':
    case '-v':
        console.log(VERSION);
        break;

    case undefined:
    case '--help':
    case '-h':
    default:
        console.log(`
  overunity v${VERSION}
  Multi-repo CI orchestrator for GitHub Actions

  Usage:
    npx overunity setup                    First-time setup wizard
    npx overunity verify-storage <url>     Verify storage after first build

  Documentation:
    https://github.com/mdproctor/overunity
`);
        if (command && command !== '--help' && command !== '-h') {
            console.error(`Unknown command: ${command}`);
            process.exit(1);
        }
        break;
}
