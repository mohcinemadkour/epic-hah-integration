.PHONY: test up down send smoke logs
test:                ## run unit + integration tests (no external services)
	cd integration-service && PYTHONPATH=. DATABASE_URL=sqlite+pysqlite:///:memory: pytest -q
up:                  ## start the full local stack
	docker compose up -d --build
down:
	docker compose down
send:                ## pipe an HL7 file to the MLLP listener: make send MSG=samples/adt_a01_admit.hl7
	python3 scripts/send_hl7.py --host localhost --port 6661 --file $(MSG)
smoke:               ## end-to-end: send admit, then read it back from the FHIR server
	python3 scripts/send_hl7.py --host localhost --port 6661 --file samples/adt_a01_admit.hl7
	@sleep 2
	curl -s "http://localhost:8080/fhir/Patient?identifier=E1000001" | head -c 400
logs:
	docker compose logs -f integration-service mirth
