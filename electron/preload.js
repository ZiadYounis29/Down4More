const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('down4moreShell', {
  wrapper: 'electron',
  platform: process.platform,
});
