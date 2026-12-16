#!/usr/bin/env bash
set -eu
cp -R "$(dirname "$0")/files/." .
export ICM_DB="$PWD/icm.db"
icm import --from-export seed.jsonl
icm memoir create --name=parcel --description="How the Parcel shipping service is built"
icm memoir add-concept --memoir=parcel --name=overview \
  --definition="Parcel sends shipments to a carrier API and prints labels. Details are in the decisions-parcel topic." \
  --labels=type:overview,src:01DREAM000
icm memoir add-concept --memoir=parcel --name=carrier-retries \
  --definition="Calls to the carrier API are retried: the HTTP retry limit is 5 attempts, so a short outage does not lose a shipment." \
  --labels=type:decision,src:01DREAM000
icm memoir add-concept --memoir=parcel --name=weight-rounding \
  --definition="The carrier API rejects weights with more than two decimals, so they are rounded half up before sending." \
  --labels=type:constraint,src:01DREAM000
icm memoir link --memoir=parcel --from=carrier-retries --to=overview --relation=part-of
icm memoir link --memoir=parcel --from=weight-rounding --to=overview --relation=part-of
