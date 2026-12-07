(ns ratchets.test
  (:require [clojure.java.shell :as shell]
            [clojure.test :refer [deftest is]]
            [ratchets.main :as main]))
(deftest driver-contract
  (let [result (shell/sh (or (System/getenv "RATCHETS_TEST_PYTHON")
                             "/var/tmp/forge/rexaudit/venv/bin/python")
                         "-m" "unittest" "discover" "-s" "test" "-p" "test_*.py" "-v")]
    (is (zero? (:exit result)) (str (:out result) (:err result)))))
(defn -main [& _] (System/exit (main/run! ["make" "test"] {})))
