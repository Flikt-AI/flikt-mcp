# Connect Flikt to Claude

Ask Claude about your Flikt plan reviews: your projects, the findings, cost
exposure and RFI wording. You sign in with your normal Flikt login, and there
is nothing to install.

You'll need a Flikt account and Claude, either at **claude.ai** or in the
**Claude desktop app**.

## Set it up

1. Open Claude's connectors page: <https://claude.ai/customize/connectors>
2. Click **Add**, then **Add custom connector**.
3. Paste this address and click **Continue**:
   ```
   https://mcp.flikt.ai/mcp
   ```
4. Name it **Flikt**. Leave the other settings as they are and click **Add**.
5. Click **Connect**. Sign in to Flikt and click **Allow**.
6. Open a new chat and ask: *"List my Flikt projects."*

**On a Claude Team or Enterprise plan?** An Owner adds the connector first,
under **Organization settings > Connectors**. Then each person clicks
**Connect** and signs in.

## What to ask

- "What are the top risks on [your project]?"
- "Which findings are waiting on the structural engineer?"
- "What is the total cost exposure on [your project]?"
- "Draft the RFI for finding F012."

Claude sees only the projects in your Flikt account. To download the RFI
package as a PDF, open the project in Flikt. Starting a new review still runs
through your normal Flikt plan and billing.

## If something goes wrong

- **"Client does not exist":** remove the Flikt connector in Claude, then add
  it again with the steps above. Reconnecting the old one won't fix it.
- **Claude can't register or connect:** remove the connector and add it again.
  This time, under **OAuth client**, choose **Your own OAuth client**, paste
  the ID below and leave the secret blank. The ID is public and safe to share.
  ```
  K3y2QQQdhnaa4Smt
  ```
- **You don't see your projects:** sign in with the Flikt account that owns
  them, then click **Connect** again.
- **Still stuck?** Email support@flikt.ai.
