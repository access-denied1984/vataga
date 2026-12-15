Feature: A former hub returns as a runner
  A runner promoted to hub tells the hub it replaced the new term; the former hub, when it comes back, becomes a runner of the new hub.
  Legacy repository settings named like former-hub-<UTC stamp>.toml (with an optional numeric suffix) are indistinguishable from archives.
  Move those settings by hand to .fleet-repositories/<repository>.toml; archives remain in fleet.

  Rule: Only a higher term demotes a hub

    Scenario: The former hub returns
      Given beta was promoted to hub while the hub alpha was gone
      When alpha answers again
      Then beta tells alpha its term and its URL with its own machine token until alpha answers
      And alpha keeps the settings only a hub decides in fleet/former-hub-<stamp>.toml, never over an earlier file
      And alpha points hub.url at beta, keeps hub.port and restarts as a runner with its own token
      And the runners of alpha that poll it are redirected to beta by its 409 answers

    Scenario: A term that is not higher
      Given a hub holds a term
      When a machine tells it an equal or a lower term
      Then the hub answers 409 with its term and stays a hub
