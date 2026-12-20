import { controlCommand, initialize } from './pause-control.mjs';

const [action, path = '/control/control.sqlite'] = process.argv.slice(2);
if (!['init', 'status', 'pause', 'resume'].includes(action)) {
  console.error('usage: node pause-control-cli.mjs init|status|pause|resume [control.sqlite]');
  process.exitCode = 2;
} else {
  try {
    if (action === 'init') {
      initialize(path);
      console.log('paused');
    } else console.log(controlCommand(path, action));
  } catch (error) {
    console.error(`pause control failed: ${error.message}`);
    process.exitCode = 1;
  }
}