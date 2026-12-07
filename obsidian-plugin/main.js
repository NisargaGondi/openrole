/**
 * OpenRole Sync — MVP Obsidian community plugin.
 * Shows sync status from 99-System/sync-manifest.json and Health.md.
 * "Import now" runs openrole.vault.import via shell (user must configure path).
 */
const { Plugin, Notice, Modal, Setting } = require("obsidian");

const MANIFEST_REL = "99-System/sync-manifest.json";
const HEALTH_REL = "99-System/Health.md";

class ImportModal extends Modal {
  constructor(app, plugin) {
    super(app);
    this.plugin = plugin;
  }
  onOpen() {
    const { contentEl } = this;
    contentEl.createEl("h2", { text: "OpenRole Import" });
    contentEl.createEl("p", {
      text: "Run from terminal for full import:",
    });
    contentEl.createEl("pre", {
      text: "cd /path/to/openrole && python -m openrole.vault.import",
    });
    new Setting(contentEl).addButton((btn) =>
      btn.setButtonText("Copy command").onClick(() => {
        navigator.clipboard.writeText(
          "python -m openrole.vault.import"
        );
        new Notice("Import command copied");
      })
    );
  }
  onClose() {
    this.contentEl.empty();
  }
}

class OpenRoleSyncPlugin extends Plugin {
  async onload() {
    this.statusBarItem = this.addStatusBarItem();
    this.statusBarItem.setText("OpenRole: …");
    await this.refreshStatus();

    this.addCommand({
      id: "openrole-import-now",
      name: "OpenRole: Import now (show CLI)",
      callback: () => new ImportModal(this.app, this).open(),
    });

    this.addCommand({
      id: "openrole-refresh-status",
      name: "OpenRole: Refresh sync status",
      callback: () => this.refreshStatus(),
    });

    this.registerInterval(
      window.setInterval(() => this.refreshStatus(), 60_000)
    );
  }

  async refreshStatus() {
    try {
      const adapter = this.app.vault.adapter;
      const manifestRaw = await adapter.read(MANIFEST_REL);
      const data = JSON.parse(manifestRaw);
      const updated = data.updated_at || "unknown";
      this.statusBarItem.setText(`OpenRole: ${updated}`);
      this.statusBarItem.setTooltip(
        `Last vault export: ${updated}\nClick: OpenRole commands`
      );
    } catch (e) {
      this.statusBarItem.setText("OpenRole: no sync");
      this.statusBarItem.setTooltip(String(e));
    }
  }

  onunload() {
    this.statusBarItem?.remove();
  }
}

module.exports = OpenRoleSyncPlugin;
