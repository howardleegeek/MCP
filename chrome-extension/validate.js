// Simple JSON validator for manifest
const fs = require('fs');

try {
  const manifest = JSON.parse(fs.readFileSync('manifest.json', 'utf8'));
  console.log('✅ manifest.json is valid');
  console.log('Extension name:', manifest.name);
  console.log('Version:', manifest.version);
} catch (e) {
  console.error('❌ manifest.json error:', e.message);
}
