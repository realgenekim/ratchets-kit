(require '[clojure.edn :as edn]
         '[clojure.string :as str]
         '[rewrite-clj.node :as node]
         '[rewrite-clj.parser :as parser])

(def js-marker
  #"<(?i:script)\b|\bfunction\s*\(|\b(?:addEventListener|querySelector)\b|\b(?:document|window)\.|\.classList\b|\bfetch\s*\(")

(def declaration #"(?:--)?[a-zA-Z][\w-]*\s*:\s*[^;{}\s][^;{}]*")
(def css-rule
  #"(?i)<style\b|(?:^|[\s}])(?:[a-zA-Z.#:*_\[][^{;<>]*)\{\s*(?:--)?[a-zA-Z][\w-]*\s*:\s*[^;{}\s][^;{}]*;[^{}]*\}")

(defn embedded? [value style?]
  (let [statements (remove str/blank? (str/split value #";"))]
    (or (re-find js-marker value)
        (and (str/includes? value "=>") (str/includes? value "{"))
        (re-find css-rule value)
        (and (<= 3 (count statements))
             (or style?
                 (not-every? #(re-matches declaration (str/trim %)) statements))))))

(defn literal-string [form]
  (when (str/starts-with? (node/string form) "\"")
    (node/sexpr form)))

(defn attribute-key [form]
  (let [printed (node/string form)]
    (cond
      (str/starts-with? printed "\"") (node/sexpr form)
      (= :token (node/tag form)) (str/replace-first printed #"^:" ""))))

(defn exempt? [attribute exemptions]
  (some (fn [key]
          (if (str/ends-with? key "*")
            (str/starts-with? (or attribute "") (subs key 0 (dec (count key))))
            (= key attribute)))
        exemptions))

(defn forms [form]
  (remove #(or (node/printable-only? %) (= :uneval (node/tag %)))
          (node/children form)))

(declare count-form)

(defn count-map [children exemptions]
  (loop [[key value & tail :as entries] children
         total 0]
    (cond
      (nil? key) total
      (and (= :reader-macro (node/tag key))
           (= "?@" (node/string (first (forms key)))))
      (let [branches (take-nth 2 (rest (forms (second (forms key)))))]
        (recur (rest entries)
               (+ total (reduce + (map #(count-map (forms %) exemptions) branches)))))
      :else
      (recur tail (+ total (count-form key nil exemptions)
                     (if value (count-form value (attribute-key key) exemptions) 0))))))

(defn count-form [form attribute exemptions]
  (cond
    (= :uneval (node/tag form)) 0
    (node/inner? form)
    (let [children (forms form)]
      (case (node/tag form)
        :map (count-map children exemptions)
        :vector (let [context (when (= ":style" (some-> children first node/string)) "style")]
                  (reduce + (map #(count-form % context exemptions) children)))
        (reduce + (map #(count-form % nil exemptions) children))))
    :else
    (if (and (not (exempt? attribute exemptions))
             (some-> (literal-string form) (embedded? (= attribute "style"))))
      1
      0)))

(let [[exemptions paths] (edn/read-string (slurp *in*))]
  (prn (mapv (fn [path]
               (try
                 (count-form (parser/parse-string-all (slurp path)) nil exemptions)
                 (catch Exception error
                   (throw (ex-info (str "Cannot scan " path) {} error)))))
             paths)))
